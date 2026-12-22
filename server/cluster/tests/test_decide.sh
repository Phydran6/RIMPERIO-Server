#!/bin/bash
# shellcheck disable=SC2034  # D_*-Variablen werden von decide() gelesen
# ---------------------------------------------------------------------------
# Datei:        server/cluster/tests/test_decide.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.16.00.00
# Beschreibung: Tests fuer die Failover-Entscheidung (decide) und die
#               Hilfsfunktionen von rimperio-cluster - ohne Docker, ohne Netz.
#
#   bash server/cluster/tests/test_decide.sh
#
# Jede Zeile ist eine Lage im Cluster und die einzig richtige Antwort darauf.
# Wer decide() aendert, muss hier sehen, was sich dadurch verschiebt.
# ---------------------------------------------------------------------------
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../rimperio-cluster.sh
RIMPERIO_CLUSTER_LIB=1 source "$HERE/../rimperio-cluster.sh"

pass=0; failed=0

reset_inputs() {
    D_LOCAL="standby"; D_LAST_ROLE="standby"; D_STREAMING="yes"; D_NOTSTREAM_SECS=0
    D_VRRP="BACKUP"; D_PEER_SEEN="yes"; D_PEER_PG="primary"; D_PEER_VRRP="MASTER"
    D_PEER_ICMP="yes"; D_GW_OK="yes"; D_GW_DOWN_SECS=0; D_PEER_LOST_SECS=0; D_PEER_PGDOWN_SECS=0
    D_BOOT_SECS=1000; D_DATA_CMP="older"; D_NODE_ID=2
    D_NET_MODE="vip"; D_DNS_OWNER="unknown"; D_FAILBACK_READY="no"
}

# expect "Beschreibung" ERWARTUNG VAR=WERT ...
expect() {
    local desc="$1" want="$2"; shift 2
    reset_inputs
    local kv
    for kv in "$@"; do printf -v "${kv%%=*}" '%s' "${kv#*=}"; done
    local got; got="$(decide)"
    if [ "$got" = "$want" ]; then
        pass=$((pass + 1))
    else
        failed=$((failed + 1))
        echo "FEHLER: $desc - erwartet '$want', bekommen '$got' ($*)"
    fi
}

check() {  # check "Beschreibung" ERWARTUNG ERGEBNIS
    if [ "$2" = "$3" ]; then pass=$((pass + 1)); else failed=$((failed + 1)); echo "FEHLER: $1 - erwartet '$2', bekommen '$3'"; fi
}

# --- Normalbetrieb ----------------------------------------------------------
expect "Standby folgt, alles gut" none
expect "Primary, Partner Standby" none D_LOCAL=primary D_PEER_PG=standby D_VRRP=MASTER D_PEER_VRRP=BACKUP
expect "Primary, Partner weg - bleibt Primary" none D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_PEER_LOST_SECS=999 D_VRRP=MASTER
expect "VIP liegt beim Standby - Datenbank bleibt trotzdem" none D_VRRP=MASTER D_PEER_VRRP=BACKUP

# --- Ausfall des Primary ------------------------------------------------------
expect "Partner tot, wir MASTER, Gateway ok, 60 s" promote \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=60
expect "Partner tot, aber erst 59 s (Konzept: laenger als 60 s)" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=59
expect "Partner tot, aber wir sind nicht MASTER" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=BACKUP D_PEER_LOST_SECS=999
expect "Partner tot, wir MASTER, aber Gateway weg (wir sind isoliert)" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_GW_OK=no D_PEER_LOST_SECS=999
expect "Partner pingt, Steuerung weg - erst nach Karenz" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=yes D_VRRP=MASTER D_PEER_LOST_SECS=70
expect "Partner pingt, Steuerung lange weg" promote \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=yes D_VRRP=MASTER D_PEER_LOST_SECS=75
expect "keepalived unbekannt - nie uebernehmen" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=UNKNOWN D_PEER_LOST_SECS=999
expect "Wir im FAULT - nie uebernehmen" none \
    D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=FAULT D_PEER_LOST_SECS=999

# --- Partner erreichbar, aber seine Datenbank laeuft nicht ---------------------
expect "Datenbank des Partners kurz weg (Neustart)" none D_PEER_PG=down D_PEER_PGDOWN_SECS=20
expect "Datenbank des Partners lange weg - abschotten, uebernehmen" fence_peer_promote D_PEER_PG=down D_PEER_PGDOWN_SECS=120

# --- Kaltstart (beide nach Stromausfall abgeschottet) ------------------------
expect "Beide abgeschottet, wir neuer" promote D_LOCAL=fenced D_LAST_ROLE=primary D_PEER_PG=fenced D_DATA_CMP=newer
expect "Beide abgeschottet, wir aelter" none D_LOCAL=fenced D_LAST_ROLE=standby D_PEER_PG=fenced D_DATA_CMP=older
expect "Beide abgeschottet, gleich, wir MASTER" promote D_LOCAL=fenced D_PEER_PG=fenced D_DATA_CMP=equal D_VRRP=MASTER D_PEER_VRRP=BACKUP
expect "Beide abgeschottet, gleich, Partner MASTER" none D_LOCAL=fenced D_PEER_PG=fenced D_DATA_CMP=equal D_VRRP=BACKUP D_PEER_VRRP=MASTER
expect "Beide abgeschottet, gleich, keiner MASTER, Knoten 1" promote D_LOCAL=fenced D_PEER_PG=fenced D_DATA_CMP=equal D_VRRP=BACKUP D_PEER_VRRP=BACKUP D_NODE_ID=1
expect "Beide abgeschottet, gleich, keiner MASTER, Knoten 2" none D_LOCAL=fenced D_PEER_PG=fenced D_DATA_CMP=equal D_VRRP=BACKUP D_PEER_VRRP=BACKUP D_NODE_ID=2
expect "Abgeschottet, Partner weg, Start erst kurz her" none \
    D_LOCAL=fenced D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=999 D_BOOT_SECS=20
expect "Abgeschottet, Partner weg, Start lange her, MASTER" promote \
    D_LOCAL=fenced D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=999 D_BOOT_SECS=120

# --- Rueckkehr nach Ausfall --------------------------------------------------
expect "Alter Primary kommt zurueck, Partner ist Primary - neu aufbauen" rejoin \
    D_LOCAL=fenced D_LAST_ROLE=primary D_PEER_PG=primary
expect "Alter Standby kommt zurueck - einfach folgen" become_standby \
    D_LOCAL=fenced D_LAST_ROLE=standby D_PEER_PG=primary
expect "Standby empfaengt lange nichts - neu aufbauen" rejoin D_STREAMING=no D_NOTSTREAM_SECS=200
expect "Standby empfaengt kurz nichts" none D_STREAMING=no D_NOTSTREAM_SECS=10

# --- Zwei Primaries (nach Netztrennung) --------------------------------------
expect "Split: wir MASTER" split_keep D_LOCAL=primary D_PEER_PG=primary D_VRRP=MASTER D_PEER_VRRP=BACKUP D_DATA_CMP=equal
expect "Split: Partner MASTER" rejoin D_LOCAL=primary D_PEER_PG=primary D_VRRP=BACKUP D_PEER_VRRP=MASTER D_DATA_CMP=equal
expect "Split: keiner MASTER, wir neuer" split_keep D_LOCAL=primary D_PEER_PG=primary D_VRRP=BACKUP D_PEER_VRRP=BACKUP D_DATA_CMP=newer
expect "Split: Daten gehen vor VRRP" rejoin D_LOCAL=primary D_PEER_PG=primary D_VRRP=MASTER D_PEER_VRRP=BACKUP D_DATA_CMP=older

# --- Primary ist selbst abgeschnitten ----------------------------------------
expect "Primary: Gateway und Partner weg - selbst abschotten" fence_self \
    D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_GW_OK=no D_GW_DOWN_SECS=5 D_PEER_LOST_SECS=5
expect "Primary: Gateway erst kurz weg" none \
    D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_GW_OK=no D_GW_DOWN_SECS=2 D_PEER_LOST_SECS=9
expect "Primary: Gateway weg, Partner aber da" none \
    D_LOCAL=primary D_PEER_PG=standby D_GW_OK=no D_GW_DOWN_SECS=99
expect "Primary: Partner haelt VIP, lange nicht steuerbar" fence_self \
    D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=yes D_VRRP=BACKUP D_PEER_LOST_SECS=45
expect "Primary: Partner haelt VIP, kurz nicht steuerbar" none \
    D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=yes D_VRRP=BACKUP D_PEER_LOST_SECS=30
expect "Primary: wir halten VIP, Partner weg" none \
    D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=999

# --- Rueckkehr zu Knoten 1 (failback) --------------------------------------
expect "Knoten 1 Standby, bereit - holt zurueck" failback D_NODE_ID=1 D_FAILBACK_READY=yes
expect "Knoten 1 Standby, noch nicht bereit" none D_NODE_ID=1 D_FAILBACK_READY=no
expect "Knoten 2 Standby holt nie zurueck" none D_NODE_ID=2 D_FAILBACK_READY=yes
expect "Knoten 1 empfaengt nicht - kein failback" none D_NODE_ID=1 D_FAILBACK_READY=yes D_STREAMING=no D_NOTSTREAM_SECS=5
expect "Knoten 1 Primary - nichts zu tun" none D_LOCAL=primary D_PEER_PG=standby D_NODE_ID=1 D_FAILBACK_READY=yes D_VRRP=MASTER

# --- Getrennte Netze (DNS-Failover) ------------------------------------------
expect "DNS: Partner tot, eigene Pruefung ok, 60 s" promote \
    D_NET_MODE=dns D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_PEER_LOST_SECS=61
expect "DNS: Partner tot, aber externes Ziel weg" none \
    D_NET_MODE=dns D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=FAULT D_GW_OK=no D_PEER_LOST_SECS=999
expect "DNS: Primary sieht Partner nicht, Eintrag zeigt auf Partner - sofort abschotten" fence_self \
    D_NET_MODE=dns D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_DNS_OWNER=peer D_PEER_LOST_SECS=3
expect "DNS: Primary sieht Partner nicht, Eintrag bei uns - bleibt" none \
    D_NET_MODE=dns D_LOCAL=primary D_PEER_SEEN=no D_PEER_PG=unknown D_PEER_ICMP=no D_VRRP=MASTER D_DNS_OWNER=self D_PEER_LOST_SECS=999
expect "DNS: Primary, Partner Standby, Eintrag beim Partner - zurueckholen" dns_claim \
    D_NET_MODE=dns D_LOCAL=primary D_PEER_PG=standby D_VRRP=MASTER D_DNS_OWNER=peer
expect "DNS: Primary, Eintrag unbekannt (Anbieter weg) - nichts tun" none \
    D_NET_MODE=dns D_LOCAL=primary D_PEER_PG=standby D_VRRP=MASTER D_DNS_OWNER=unknown
expect "VIP-Modus kennt keinen DNS-Eintrag" none \
    D_NET_MODE=vip D_LOCAL=primary D_PEER_PG=standby D_VRRP=MASTER D_DNS_OWNER=peer

# Die Abschottung muss VOR der Uebernahme durch den Partner greifen.
check "ISOLATION_GRACE < DEAD_GRACE" yes "$([ "$ISOLATION_GRACE" -lt "$DEAD_GRACE" ] && echo yes || echo no)"
check "SELFFENCE_GRACE < CONTROL_GRACE" yes "$([ $((SELFFENCE_GRACE + 10)) -le "$CONTROL_GRACE" ] && echo yes || echo no)"
check "SELFFENCE_GRACE < DEAD_GRACE" yes "$([ "$SELFFENCE_GRACE" -lt "$DEAD_GRACE" ] && echo yes || echo no)"
check "Failover nach 60 s (Konzept)" 60 "$DEAD_GRACE"
for to in 20 45 60 120 600; do
    apply_timings "$to"
    check "Reihenfolge bei $to s" yes "$([ "$ISOLATION_GRACE" -lt "$DEAD_GRACE" ] && [ "$SELFFENCE_GRACE" -lt "$DEAD_GRACE" ] \
        && [ "$DEAD_GRACE" -lt "$CONTROL_GRACE" ] && [ "$ISOLATION_GRACE" -lt "$SELFFENCE_GRACE" ] && echo yes || echo no)"
done
apply_timings 5;   check "Untergrenze 20 s" 20 "$DEAD_GRACE"
apply_timings abc; check "Unsinn -> 60 s" 60 "$DEAD_GRACE"
apply_timings 60

# --- Symmetrie: in keiner Lage duerfen BEIDE Seiten uebernehmen -------------
# Fuer jede Kombination wird decide() aus Sicht beider Knoten gerechnet.
flip_cmp() { case "$1" in newer) echo older ;; older) echo newer ;; *) echo "$1" ;; esac; }
sym_fail=0
for l in primary standby fenced; do
  for p in primary standby fenced; do
    for lv in MASTER BACKUP; do
      for pv in MASTER BACKUP; do
        [ "$lv" = MASTER ] && [ "$pv" = MASTER ] && continue
        for cmp in newer older equal; do
          reset_inputs
          D_LOCAL=$l; D_PEER_PG=$p; D_VRRP=$lv; D_PEER_VRRP=$pv; D_DATA_CMP=$cmp; D_NODE_ID=1
          D_LAST_ROLE=$l; D_STREAMING=yes
          a="$(decide)"
          D_LOCAL=$p; D_PEER_PG=$l; D_VRRP=$pv; D_PEER_VRRP=$lv; D_DATA_CMP="$(flip_cmp $cmp)"; D_NODE_ID=2
          D_LAST_ROLE=$p
          b="$(decide)"
          ends_primary() {  # endet dieser Knoten als Primary?
              case "$2" in
                  promote|fence_peer_promote|split_keep|failback) return 0 ;;
                  rejoin|become_standby) return 1 ;;
                  none) [ "$1" = primary ] ;;
              esac
          }
          if ends_primary "$l" "$a" && ends_primary "$p" "$b"; then
              echo "FEHLER Symmetrie: $l/$lv vs $p/$pv ($cmp): $a / $b"
              sym_fail=$((sym_fail + 1))
          fi
        done
      done
    done
  done
done
if [ "$sym_fail" -eq 0 ]; then pass=$((pass + 1)); else failed=$((failed + sym_fail)); fi

# --- Hilfsfunktionen ---------------------------------------------------------
check "LSN-Vergleich" newer "$(compare_data 2 1/A0 2 0/FFFFFFFF)"
check "Zeitleiste vor LSN" newer "$(compare_data 3 0/1 2 9/0)"
check "gleich" equal "$(compare_data 1 0/16B3F00 1 0/16B3F00)"
check "unbekannt" unknown "$(compare_data "" "" 1 0/1)"
check "lsn_int" 4294967306 "$(lsn_int 1/A)"
check "gleiches Netz" yes "$(same_subnet 192.168.10.5 192.168.10.200 24 && echo yes || echo no)"
check "anderes Netz" no "$(same_subnet 192.168.10.5 192.168.11.5 24 && echo yes || echo no)"
check "Secret zu kurz" no "$(valid_secret abcDEF1234567890123 && echo yes || echo no)"
check "Secret 20 Zeichen" yes "$(valid_secret abcDEF12345678901234 && echo yes || echo no)"
check "Secret mit Sonderzeichen" no "$(valid_secret 'abcDEF1234567890123$' && echo yes || echo no)"
s="$(gen_secret 48)"
check "gen_secret Laenge" 48 "${#s}"
check "gen_secret alphanumerisch" yes "$(valid_secret "$s" && echo yes || echo no)"
check "Hostname gueltig" yes "$(valid_host rmm-a.example.de && echo yes || echo no)"
check "Hostname mit Leerzeichen" no "$(valid_host 'a b' && echo yes || echo no)"
check "Hostname mit Semikolon" no "$(valid_host 'a;id' && echo yes || echo no)"
check "IP gueltig" yes "$(valid_ipv4 10.0.0.1 && echo yes || echo no)"
check "IP ungueltig" no "$(valid_ipv4 10.0.0.300 && echo yes || echo no)"
check "Schluessel gueltig" yes "$(valid_pubkey 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGkqB4w1mZr0yC8pJx3d5r5vO2m8m9z6e7lV3c9Qk0xY rimperio-cluster-ctl@a' && echo yes || echo no)"
check "Schluessel mit Optionen eingeschleust" no "$(valid_pubkey 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGkqB4w1mZr0yC8pJx3d5r5vO2m8m9z6e7lV3c9Qk0xY x
command="sh" ssh-ed25519 AAAA' && echo yes || echo no)"
check "Version neuer" yes "$(version_gt 0.25.1 0.25.0 && echo yes || echo no)"
check "Version Minor neuer" yes "$(version_gt v0.26.0 0.25.9 && echo yes || echo no)"
check "Version gleich" no "$(version_gt 0.25.0 0.25.0 && echo yes || echo no)"
check "Version aelter" no "$(version_gt 0.24.9 0.25.0 && echo yes || echo no)"
check "Version Major" yes "$(version_gt 1.0.0 0.99.99 && echo yes || echo no)"
check "Version unlesbar" no "$(version_gt abc 0.25.0 && echo yes || echo no)"
check "Mindestversion gleich" yes "$(version_ge 0.58.0 0.58.0 && echo yes || echo no)"
check "Mindestversion neuer" yes "$(version_ge v0.58.1 0.58.0 && echo yes || echo no)"
check "Mindestversion aelter" no "$(version_ge 0.57.9 0.58.0 && echo yes || echo no)"
check "Mindestversion leer" no "$(version_ge '' 0.58.0 && echo yes || echo no)"
# Anmeldung beim Partner: Besitzer, solange sein Passwort in der .env steht,
# sonst (kurzlebige Konten) das Replikationskonto.
T_ENV="$(mktemp -d)"
login_user() { printf '%s\n' "$1" > "$T_ENV/.env"; INSTALL_DIR="$T_ENV"; peer_db_login; echo "$PEER_DB_USER"; }
check "Partner mit Passwort: Besitzer" "rimperio" "$(login_user DB_PASSWORD=abcdefghijklmnopqrstuvwxyz)"
check "Partner ohne Passwort: Replikationskonto" "rimperio_repl" "$(login_user DB_PASSWORD=)"
rm -rf "$T_ENV"
check "Ref Tag" yes "$(valid_ref v0.25.0 && echo yes || echo no)"
check "Ref Commit" yes "$(valid_ref 0123456789abcdef0123456789abcdef01234567 && echo yes || echo no)"
check "Ref mit Optionen" no "$(valid_ref '--upload-pack=x' && echo yes || echo no)"
check "Ref Zweig" no "$(valid_ref main && echo yes || echo no)"
check "FQDN" yes "$(valid_fqdn rimperio.example.de && echo yes || echo no)"
check "FQDN ohne Punkt" no "$(valid_fqdn rimperio && echo yes || echo no)"
check "TTL 60" yes "$(valid_ttl 60 && echo yes || echo no)"
check "TTL zu klein" no "$(valid_ttl 5 && echo yes || echo no)"
check "Anbieter" yes "$(valid_dns_provider cloudflare && echo yes || echo no)"
check "Anbieter unbekannt" no "$(valid_dns_provider 'x;id' && echo yes || echo no)"
check "Beitrittscode 48" 48 "$JOIN_TOKEN_LEN"
check "Beitritt 1 h" 3600 "$JOIN_TTL"
check "JSON-Escaping" '"a\"b\\c d"' "$(json_str 'a"b\c
d')"

echo "decide: $pass ok, $failed Fehler"
[ "$failed" -eq 0 ]
