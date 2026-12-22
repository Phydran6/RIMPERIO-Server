#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/dbserver/test-dbserver.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.22.30.00
# Beschreibung: Prüft rimperio-db.sh gegen echte PostgreSQL-Container: anlegen,
#               nur TLS und nur die eigene Datenbank, versiegeltes Passwort,
#               neues Passwort, Sicherung (auch eine abgeschnittene), Zurück-
#               spielen, angehalten, löschen. "install" läuft hier nicht (braucht
#               systemd). Braucht root und docker; Aufruf über
#               scripts/check.sh dbserver.
# ---------------------------------------------------------------------------
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
T="$(mktemp -d)"
export RIMPERIO_DB_BASE="$T/base"
N="rtest-$$"; ROLE="rtest_$$"; bad=0
cleanup() {
    docker rm -f "db-$N" >/dev/null 2>&1; docker network rm "db-${N}_default" >/dev/null 2>&1
    rm -rf "$T"
}
trap cleanup EXIT
db() { bash ./rimperio-db.sh "$@" 2>>"$T/log"; }
ok()   { echo "ok   $1"; }
nok()  { echo "FEHLER $1"; bad=1; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else nok "$1: erwartet „$3“, war „$2“"; fi; }
fails() { local t="$1" out; shift; if out="$(db "$@")"; then nok "$t: ging durch"; elif grep -q '^@@FAIL=' <<<"$out"; then ok "$t"; else nok "$t: ohne Meldung"; fi; }
sql()  { docker exec -i -e PGPASSWORD="$PW" "db-$N" psql -XAtq "host=127.0.0.1 user=${U:-$ROLE} dbname=${D:-$ROLE} sslmode=${M:-require}" -c "$1" 2>&1; }
pw()   { cat "$RIMPERIO_DB_BASE/$N/secret/password"; }

umask 077
mkdir -p "$RIMPERIO_DB_BASE/ca" "$RIMPERIO_DB_BASE/backups"; chmod 0711 "$T" "$RIMPERIO_DB_BASE"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 -subj "/CN=Test-CA" \
    -addext "basicConstraints=critical,CA:TRUE" -keyout "$RIMPERIO_DB_BASE/ca/ca.key" -out "$RIMPERIO_DB_BASE/ca/ca.crt" 2>/dev/null
cp "$RIMPERIO_DB_BASE/ca/ca.crt" "$RIMPERIO_DB_BASE/ca/root.crt"
printf 'DB_DOMAIN=db.example.com\nDB_IP=192.0.2.10\nKEEP_DAYS=14\nAGENT_USER=gibt-es-nicht\n' > "$RIMPERIO_DB_BASE/dbserver.conf"

fails "reservierter Name" create public
fails "Name mit Sonderzeichen" create 'a;b'
fails "kein gültiges Netz" create "$N" --allow 'unsinn'
db --json create "$N" --allow 127.0.0.0/8 --description "--json" > "$T/create.json" || { cat "$T/log"; nok "anlegen"; exit 1; }
is "angelegt" "$(jq -r '.health + " " + .description' "$T/create.json")" "healthy --json"
PW="$(pw)"
is "Anmeldung mit TLS" "$(sql 'select 1')" 1
grep -q 'no encryption' <<<"$(M=disable sql 'select 1')" && ok "ohne TLS abgelehnt" || nok "ohne TLS abgelehnt"
grep -q 'rejects' <<<"$(D=postgres sql 'select 1')" && ok "fremde Datenbank abgelehnt" || nok "fremde Datenbank abgelehnt"
grep -q 'rejects' <<<"$(U=postgres sql 'select 1')" && ok "Superuser von außen abgelehnt" || nok "Superuser von außen abgelehnt"
openssl verify -CAfile "$RIMPERIO_DB_BASE/ca/root.crt" -verify_hostname "$N.db.example.com" "$RIMPERIO_DB_BASE/$N/tls/server.crt" >/dev/null 2>&1 \
    && ok "Zertifikat passt zum Namen" || nok "Zertifikat passt zum Namen"

openssl genrsa -out "$T/k" 2048 2>/dev/null
db --json credentials "$N" --seal "$(openssl pkey -in "$T/k" -pubout | base64 -w0)" > "$T/cred.json"
grep -q "$PW" "$T/cred.json" && nok "Passwort steht offen in der Antwort" || ok "Passwort nur verpackt"
is "Passwort auspacken" "$(jq -r .password_sealed "$T/cred.json" | base64 -d | openssl pkeyutl -decrypt -inkey "$T/k" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256)" "$PW"

db rotate "$N"; OLD="$PW"
PW="$OLD"; grep -q 'authentication failed' <<<"$(sql 'select 1')" && ok "altes Passwort gilt nicht mehr" || nok "altes Passwort gilt nicht mehr"
PW="$(pw)"; is "neues Passwort gilt" "$(sql 'select 1')" 1

sql "create table t as select g, md5(g::text) h from generate_series(1,50000) g" >/dev/null
db backup "$N"; F="$(db backups "$N" | head -1)"
sql "drop table t" >/dev/null
head -c 200000 "$RIMPERIO_DB_BASE/backups/$N/$F" > "$RIMPERIO_DB_BASE/backups/$N/kaputt.dump"
fails "abgeschnittene Sicherung abgelehnt" restore "$N" kaputt.dump --confirm "$N"
fails "Zurückspielen ohne Bestätigung" restore "$N" "$F"
db restore "$N" "$F" --confirm "$N" || nok "Zurückspielen"
is "Stand der Sicherung ist da" "$(sql 'select count(*) from t')" 50000

db allow "$N" 192.0.2.0/24
grep -q 'rejects' <<<"$(sql 'select 1')" && ok "fremdes Netz abgelehnt" || nok "fremdes Netz abgelehnt"
db stop "$N"
fails "rotate: angehalten" rotate "$N"
fails "restore: angehalten" restore "$N" "$F" --confirm "$N"
db allow "$N" 127.0.0.0/8 && ok "allow geht auch angehalten" || nok "allow geht auch angehalten"
db backup --all && ok "Nachtlauf überspringt Angehaltene" || nok "Nachtlauf überspringt Angehaltene"
db start "$N"; is "nach dem Start erreichbar" "$(sql 'select 1')" 1

fails "Löschen ohne Bestätigung" delete "$N"
db delete "$N" --confirm "$N" || nok "Löschen"
is "gelöscht" "$(db --json list | jq '.databases | length')" 0
[ -n "$(ls "$RIMPERIO_DB_BASE/removed/" 2>/dev/null)" ] && ls "$RIMPERIO_DB_BASE/backups/$N/"*-vor-loeschen.dump >/dev/null 2>&1 \
    && ok "Daten und letzte Sicherung bleiben" || nok "Daten und letzte Sicherung bleiben"
[ "$bad" = 0 ] || { echo "--- Meldungen"; tail -30 "$T/log"; }
exit "$bad"
