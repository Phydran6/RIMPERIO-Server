#!/usr/bin/env bash
# ==============================================================================
# Datei:        server/cluster/tests/test-openbao-cluster.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.23.15.30.00
# Beschreibung: OpenBao im Zwei-Knoten-Cluster gegen zwei echte OpenBao-
#               Container und den echten Host-Helfer (rimperio-hostd
#               bao-cluster). Jeder Knoten ist ein eigenes Compose-Projekt mit
#               eigenem Netz "vault"; der SSH-Tunnel ist durch socat ersetzt
#               (Container cluster-peer mit dem Namen des Partners, wie in
#               server/deploy/cluster.yml). Durchgespielt: Einzelserver wird
#               Knoten 1 (Adresse zieht um), Knoten 2 tritt bei (eigene Daten
#               beiseite, Nicht-Wähler), Standby fällt aus, Sperre beim
#               Abschotten, Ausfall des Leaders mit Übernahme per peers.json,
#               der alte Leader bleibt versiegelt und tritt neu bei, geplanter
#               Wechsel zurück, Auflösen.
#               Aufruf (root oder sudo, Docker): bash server/cluster/tests/test-openbao-cluster.sh
# ==============================================================================
set -u
cd "$(dirname "$0")/../../.."
REPO="$PWD"
command -v docker >/dev/null && docker info >/dev/null 2>&1 || { echo "Docker fehlt - übersprungen"; exit 0; }
SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"

W="$(mktemp -d /tmp/rimperio-baocl.XXXXXX)"
NET="rbaocl-wan-$$"
fail=0
ok()   { echo "ok   $*"; }
bad()  { echo "::error title=OpenBao-Cluster::$*"; echo "FEHLER $*"; fail=1; }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

# Der Host-Helfer uebernimmt die SSH-CA aus OpenBao nach
# /etc/ssh/rimperio_user_ca.pub, falls die Datei hier schon liegt - auf einem
# Entwicklerrechner danach wiederherstellen.
CA=/etc/ssh/rimperio_user_ca.pub
[ -f "$CA" ] && $SUDO cp -p "$CA" "$W/user_ca.bak"
cleanup() {
    [ -f "$W/user_ca.bak" ] && $SUDO cp -p "$W/user_ca.bak" "$CA"
    for n in 1 2; do
        [ -f "$W/n$n/docker-compose.yml" ] && (cd "$W/n$n" && docker compose down -v -t 1 >/dev/null 2>&1)
    done
    docker network rm "$NET" >/dev/null 2>&1
    $SUDO rm -rf "$W"
}
trap cleanup EXIT

echo "== Host-Helfer bauen"
(cd agent && CGO_ENABLED=0 go build -o "$W/hostd" ./cmd/rimperio-hostd) || { echo "Bauen fehlgeschlagen"; exit 1; }
docker network create "$NET" >/dev/null

peer_of() { [ "$1" = 1 ] && echo 2 || echo 1; }
setup_node() {  # setup_node N HOST  (openbao = Einzelserver, openbao-<n> = Cluster)
    local n="$1" host="$2" p; p="$(peer_of "$1")"
    mkdir -p "$W/n$n/etc" "$W/n$n/state"
    cat > "$W/n$n/docker-compose.yml" <<YML
name: rbaocl$n-$$
services:
  openbao:
    image: openbao/openbao:\${OPENBAO_VERSION:-2}
    user: openbao
    read_only: true
    cap_drop: [ALL]
    entrypoint: ["bao", "server", "-config=/openbao/config/rimperio.hcl"]
    environment:
      BAO_RAFT_NODE_ID: rimperio-$n
      BAO_API_ADDR: http://\${OPENBAO_HOST}:8200
      BAO_CLUSTER_ADDR: https://\${OPENBAO_HOST}:8201
    volumes:
      - bao_data:/openbao/file
      - $REPO/server/openbao/rimperio.hcl:/openbao/config/rimperio.hcl:ro
    ports:
      - "127.0.0.1:1830$n:8200"
    networks:
      vault:
        aliases: [openbao, openbao-$n]
      wan:
        aliases: [wan-$n]
  cluster-peer:
    image: alpine/socat
    entrypoint: ["sh", "-c", "socat TCP-LISTEN:8200,fork,reuseaddr TCP:wan-$p:8200 & exec socat TCP-LISTEN:8201,fork,reuseaddr TCP:wan-$p:8201"]
    networks:
      vault:
        aliases: [openbao-$p]
      wan: {}
networks:
  vault: {}
  wan:
    external: true
    name: $NET
volumes:
  bao_data: {}
YML
    printf 'OPENBAO_HOST=%s\nRIMPERIO_CLUSTER=true\n' "$host" > "$W/n$n/.env"
    cat > "$W/n$n/hostd.conf" <<CONF
INSTALL_DIR=$W/n$n
TOKEN_FILE=$W/n$n/etc/token
STATE_DIR=$W/n$n/state
BAO_ADDR=http://127.0.0.1:1830$n
CLUSTER_ROLE_FILE=$W/n$n/pg-role
CONF
}
H()    { local n="$1"; shift; $SUDO env RIMPERIO_HOSTD_CONFIG="$W/n$n/hostd.conf" "$W/hostd" "$@"; }
role() { echo "$2" | $SUDO tee "$W/n$1/pg-role" >/dev/null; }
up()   { (cd "$W/n$1" && docker compose up -d "${@:2}" >/dev/null 2>&1); }
dc()   { (cd "$W/n$1" && docker compose "${@:2}"); }
# Token: ab 0.59 mit systemd-creds verschlüsselt (openbao-token.cred), sonst
# im Klartext in openbao.json.
tok()  {
    if $SUDO test -f "$W/n$1/etc/openbao-token.cred"; then
        $SUDO systemd-creds decrypt --name=rimperio-openbao-token "$W/n$1/etc/openbao-token.cred" -
    else
        $SUDO jq -r .token "$W/n$1/etc/openbao.json"
    fi
}
kid()  { H "$1" bao-cluster status --kv 2>/dev/null | sed -n 's/^key_id=//p'; }
api()  { local n="$1" m="$2" path="$3"; shift 3; curl -s -X "$m" -H "X-Vault-Token: $(tok "$n")" "http://127.0.0.1:1830$n/v1/$path" "$@"; }
mark() { api "$1" PUT "sys/policies/acl/rimperio-test-$2" -d "{\"policy\":\"# $3\"}" -o /dev/null -w "%{http_code}"; }
seen() { api "$1" GET "sys/policies/acl/rimperio-test-$2" | jq -r '.data.policy // empty'; }
# seen_wait: direkt nach einem Wechsel leitet der Standby erst weiter, wenn
# seine Verbindung zum neuen Leader steht (bis dahin TLS-/EOF-Fehler) - bis
# zu 30 s auf den erwarteten Inhalt warten statt einmal zu lesen.
seen_wait() {
    local got=""
    for _ in $(seq 1 30); do
        got="$(seen "$1" "$2")"
        [ "$got" = "$3" ] && return 0
        sleep 1
    done
    echo "  Knoten $1 sieht \"$got\" statt \"$3\"" >&2
    return 1
}
st()   { H "$1" bao-cluster status 2>/dev/null; }
sealed() { [ "$(curl -s "http://127.0.0.1:1830$1/v1/sys/seal-status" | jq -r .sealed)" = true ]; }
wait_up() { for _ in $(seq 1 40); do curl -s "http://127.0.0.1:1830$1/v1/sys/seal-status" >/dev/null && return 0; sleep 1; done; return 1; }

echo "== Knoten 1: Einzelserver (Adresse openbao:8201)"
setup_node 1 openbao
setup_node 2 openbao-2
up 1 openbao; wait_up 1
check "Einzelserver eingerichtet"              'H 1 bao-setup --no-db >/dev/null 2>&1'
check "Merkzeichen geschrieben"                '[ "$(mark 1 a eins)" = 204 ]'

echo "== Knoten 1 wird Cluster-Knoten (Adresse openbao-1)"
printf 'OPENBAO_HOST=openbao-1\nRIMPERIO_CLUSTER=true\n' > "$W/n1/.env"; up 1 openbao cluster-peer; wait_up 1
role 1 primary
check "Platz im Verbund festgehalten"          'H 1 bao-cluster set rimperio-1 rimperio-2'
check "lead: Adresse zieht per peers.json um"  'H 1 bao-cluster lead'
s1="$(st 1)"; echo "$s1" | jq -c '{role, active, servers}'
check "Knoten 1 führt allein unter openbao-1"  'echo "$s1" | jq -e ".leads_alone == true and .servers[0].address == \"openbao-1:8201\""'
check "Daten nach dem Umzug da"                '[ "$(seen 1 a)" = "# eins" ]'
out="$(H 1 bao-cluster lead 2>&1)"; rc=$?
check "lead noch einmal: nichts zu tun"        '[ "$rc" = 0 ] && ! echo "$out" | grep -q peers.json'

echo "== Knoten 2: eigener Tresor (wie nach der Installation), dann Beitritt"
up 2 openbao cluster-peer; wait_up 2
check "Knoten 2 hat einen eigenen Tresor"      'H 2 bao-setup --no-db >/dev/null 2>&1'
role 2 standby
H 1 bao-cluster key-export | H 2 bao-cluster key-import
check "Schlüssel des Verbunds übernommen, alter beiseite" '[ "$(tok 2)" = "$(tok 1)" ] && $SUDO sh -c "ls $W/n2/etc/openbao.json.alt-*" >/dev/null 2>&1'
H 2 bao-cluster set rimperio-2 rimperio-1
check "follow: Daten beiseite, beitreten, zurückstufen" 'H 2 bao-cluster follow'
s2="$(st 2)"; echo "$s2" | jq -c '{role, active, servers}'
check "Knoten 2 folgt als Nicht-Wähler"        'echo "$s2" | jq -e ".follows == true and .active == false"'
check "Alte Daten von Knoten 2 liegen beiseite" 'dc 2 exec -T openbao sh -c "ls -d /openbao/file/.alt-*" >/dev/null 2>&1'
check "Knoten 2 sieht die Daten"               '[ "$(seen 2 a)" = "# eins" ]'
check "Schreiben über Knoten 2 (weitergeleitet)" '[ "$(mark 2 b zwei)" = 204 ] && [ "$(seen 1 b)" = "# zwei" ]'
sleep 15
check "Bleibt Nicht-Wähler (Autopilot befördert nicht)" 'st 1 | jq -e "[.servers[] | select(.voter)] | length == 1"'
check "Leader sieht den Partner folgen (Umstellung DB möglich)" 'st 1 | jq -e ".peer_follows == true and .leads_alone == true"'
check "Kurz-Status für rimperio-cluster"       'H 1 bao-cluster status --kv | grep -qx "peer_follows=true"'
check "bao-setup ohne --cluster stellt im Cluster nicht um" 'H 1 bao-setup 2>&1 | grep -q "umgestellt wird von rimperio-cluster"'

echo "== Standby fällt aus"
dc 2 stop openbao >/dev/null 2>&1
check "Leader schreibt weiter"                 '[ "$(mark 1 c drei)" = 204 ]'
up 2 openbao; wait_up 2
check "Standby nach Neustart versiegelt"       'sealed 2'
check "Helfer entsperrt den Standby"           'H 2 bao-setup --no-db >/dev/null 2>&1 && ! sealed 2'
for _ in $(seq 1 20); do [ "$(seen 2 c)" = "# drei" ] && break; sleep 1; done
check "Standby holt nach"                      '[ "$(seen 2 c)" = "# drei" ]'

echo "== Sperre: abgeschottet bleibt versiegelt"
role 2 fenced
check "Versiegeln beim Abschotten"             'H 2 bao-cluster seal && sealed 2'
check "Kein Entsperren ohne Freigabe"          '! H 2 bao-setup --no-db >/dev/null 2>&1 && sealed 2'
role 2 standby
check "Mit Freigabe wieder offen"              'H 2 bao-setup --no-db >/dev/null 2>&1 && ! sealed 2'

echo "== Ausfall des Leaders, Übernahme"
dc 1 kill openbao >/dev/null 2>&1
role 2 primary
check "Knoten 2 übernimmt (peers.json)"        'H 2 bao-cluster lead'
check "Knoten 2 führt allein"                  'st 2 | jq -e ".leads_alone == true"'
check "Daten da, schreibbar"                   '[ "$(seen 2 c)" = "# drei" ] && [ "$(mark 2 d vier)" = 204 ]'

echo "== Der alte Leader kommt zurück"
role 1 fenced
up 1 openbao; wait_up 1
check "Alter Leader bleibt versiegelt"         '! H 1 bao-setup --no-db >/dev/null 2>&1 && sealed 1'
check "lead verweigert, solange der Partner führt" '! H 1 bao-cluster lead 2>/dev/null'
role 1 standby
check "Alter Leader tritt neu bei"             'H 1 bao-cluster follow'
check "Er folgt als Nicht-Wähler"              'st 1 | jq -e ".follows == true"'
check "Er sieht die Änderung nach der Übernahme" '[ "$(seen 1 d)" = "# vier" ]'
check "Knoten 2 blieb unbeschädigt"            'st 2 | jq -e ".leads_alone == true" >/dev/null && [ "$(seen 2 d)" = "# vier" ]'

echo "== Geplanter Wechsel zurück zu Knoten 1"
check "handover auf Knoten 2"                  'H 2 bao-cluster handover'
role 2 standby; role 1 primary
started="$(dc 1 ps -q openbao | xargs docker inspect -f '{{.State.StartedAt}}')"
check "lead auf Knoten 1: schon fertig"        'H 1 bao-cluster lead'
check "ohne Neustart"                          '[ "$(dc 1 ps -q openbao | xargs docker inspect -f "{{.State.StartedAt}}")" = "$started" ]'
check "Knoten 1 führt, Knoten 2 folgt"         'st 1 | jq -e ".leads_alone" >/dev/null && st 2 | jq -e ".follows" >/dev/null'
check "Schreiben und Lesen über beide"         '[ "$(mark 1 e fuenf)" = 204 ] && seen_wait 2 e "# fuenf"'

echo "== Wiederherstellungsschlüssel im Verbund (ab 0.59)"
check "Nicht auf dem Standby"                  '! H 2 bao-recovery setup --scheme 2of3 --json >/dev/null 2>&1'
rk="$(H 1 bao-recovery setup --scheme 2of3 --json 2>/dev/null)"
check "Leader erzeugt 2 von 3"                 'echo "$rk" | jq -e "(.shares | length) == 3 and .threshold == 2"'
check "Standby hat noch die alten Teile"       '[ -n "$(kid 2)" ] && [ "$(kid 1)" != "$(kid 2)" ]'
H 1 bao-cluster key-export | H 2 bao-cluster key-import
check "Standby übernimmt die neuen Teile"      '[ "$(kid 1)" = "$(kid 2)" ]'
dc 2 restart openbao >/dev/null 2>&1; wait_up 2
check "Standby entsperrt nach Neustart allein" 'H 2 bao-setup --no-db >/dev/null 2>&1 && ! sealed 2'
if command -v systemd-creds >/dev/null 2>&1; then
    check "Kein Schlüssel im Klartext"         '! $SUDO grep -q "unseal_keys_b64\|\"token\"" "$W/n1/etc/openbao.json" "$W/n2/etc/openbao.json"'
fi
dc 2 stop openbao >/dev/null 2>&1; dc 2 start openbao >/dev/null 2>&1; wait_up 2
check "Standby mit Wiederherstellungsteilen entsperrt" 'printf "%s\n%s\n" "$(echo "$rk" | jq -r ".shares[0]")" "$(echo "$rk" | jq -r ".shares[2]")" | H 2 bao-unseal >/dev/null 2>&1 && ! sealed 2'

echo "== Auflösen"
dc 2 stop openbao >/dev/null 2>&1
check "Partner aus dem Verbund nehmen"         'H 1 bao-cluster lead --drop-peer'
check "Nur noch Knoten 1"                      'st 1 | jq -e "(.servers | length) == 1"'
check "Kein Cluster mehr"                      'H 1 bao-cluster unset && st 1 | jq -e ".cluster == false"'
check "Einzelserver entsperrt wie immer"       'H 1 bao-setup --no-db >/dev/null 2>&1'

if [ "$fail" != 0 ]; then
    for n in 1 2; do echo "--- Knoten $n"; dc "$n" logs --no-color --tail 30 openbao 2>&1 | tail -30; done
fi
exit $fail
