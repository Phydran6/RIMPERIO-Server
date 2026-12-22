#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/dbserver/tests/test-dbserver.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.23.30.00
# Beschreibung: Prüft rimperio-db.sh gegen echtes Docker und PostgreSQL:
#               anlegen, nur TLS, Netzliste, Passwortwechsel, Sicherung,
#               Zurückspielen (auch einer abgeschnittenen Sicherung), Zertifikat
#               erneuern, angehalten, löschen. Braucht root, psql, jq und ss.
#               Image wählbar mit RIMPERIO_DB_IMAGE.
#               Nicht dabei: "install" (ändert das System, braucht systemd).
# ---------------------------------------------------------------------------
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RIMPERIO_DB_BASE="$(mktemp -d)"; export RIMPERIO_DB_BASE
B="$RIMPERIO_DB_BASE"; T="$HERE/../rimperio-db.sh"; N="rdbtest"; rc=0
K="$(mktemp -d)"
cleanup() { docker rm -f "db-$N" "db-$N-2" >/dev/null 2>&1; docker network rm "db-${N}_default" "db-$N-2_default" >/dev/null 2>&1; rm -rf "$B" "$K"; }
trap cleanup EXIT
ok()  { echo "ok     $1"; }
bad() { echo "FEHLER $1"; rc=1; }
yes() { local t="$1"; shift; if "$@" >"$K/out" 2>&1; then ok "$t"; else bad "$t"; tail -5 "$K/out"; fi; }
no()  { local t="$1"; shift; if "$@" >"$K/out" 2>&1; then bad "$t"; else ok "$t"; fi; }
# Abgelehnt - und zwar aus dem erwarteten Grund.
nope() { local t="$1" why="$2"; shift 2; if "$@" >"$K/out" 2>&1 || ! grep -q "$why" "$K/out"; then bad "$t"; tail -5 "$K/out"; else ok "$t"; fi; }

# Root- und Zwischenzertifikat - so wie bei einer eigenen CA.
mkdir -p "$B/ca" "$B/backups"; chmod 0711 "$B"
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$K/root.key" -out "$B/ca/root.crt" -days 30 -subj /CN=TestRoot 2>/dev/null
openssl req -newkey rsa:2048 -nodes -keyout "$B/ca/ca.key" -out "$K/ca.csr" -subj /CN=TestIntermediate 2>/dev/null
printf 'basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign\n' > "$K/ext"
openssl x509 -req -in "$K/ca.csr" -CA "$B/ca/root.crt" -CAkey "$K/root.key" -CAcreateserial -days 30 -extfile "$K/ext" -out "$B/ca/ca.crt" 2>/dev/null
printf 'DB_DOMAIN=db.test\nDB_IP=127.0.0.1\nKEEP_DAYS=14\nAGENT_USER=keiner\n' > "$B/dbserver.conf"

no  "ungültiger Name abgelehnt" "$T" create 'Böse;x'
no  "reservierter Name abgelehnt" "$T" create backups
no  "in PostgreSQL reservierter Name abgelehnt" "$T" create public
no  "ungültiges Netz abgelehnt" "$T" create "$N" --allow 'all'
yes "anlegen" "$T" create "$N" --description 'Test "mit" Zeichen'
[ "$rc" = 0 ] || exit 1
no  "doppelt anlegen abgelehnt" "$T" create "$N"
port="$(jq -r .port "$B/$N/meta.json")"
q() { # <sslmode> <passwort> <sql> [host]
    PGPASSWORD="$2" PGCONNECT_TIMEOUT=5 psql -X -At -v ON_ERROR_STOP=1 -c "$3" \
        "host=${4:-$N.db.test} hostaddr=127.0.0.1 port=$port user=$N dbname=$N sslmode=$1 sslrootcert=$B/ca/root.crt"
}
pw="$(cat "$B/$N/secret/password")"
yes "Anmeldung mit verify-full über den DNS-Namen" q verify-full "$pw" 'SELECT 1'
nope "falscher Name: Zertifikat abgelehnt" "does not match host name" q verify-full "$pw" 'SELECT 1' falsch.test
nope "ohne TLS abgelehnt" "pg_hba.conf rejects" q disable "$pw" 'SELECT 1'
nope "falsches Passwort abgelehnt" "password authentication failed" q verify-full falsch 'SELECT 1'
nope "Superuser über das Netz abgelehnt" "pg_hba.conf rejects" env PGPASSWORD="$(cat "$B/$N/secret/superuser")" psql -X -c 'SELECT 1' "host=127.0.0.1 port=$port user=postgres dbname=postgres sslmode=require"
yes "pgvector rechnet, Tabellen anlegen" q verify-full "$pw" "CREATE TABLE t(id int, v vector(3)); INSERT INTO t VALUES (1,'[1,2,3]'),(2,'[4,5,6]'); SELECT id FROM t ORDER BY v <-> '[1,2,3]' LIMIT 1"

"$T" --json list > "$K/list"
yes "Liste als JSON" jq -e --arg n "$N" '.domain=="db.test" and (.databases|length==1) and (.databases[0] | .name==$n and .health=="healthy" and .size>0 and .cert_until!="" and .last_backup=="")' "$K/list"
openssl genrsa -out "$K/k" 3072 2>/dev/null; openssl pkey -in "$K/k" -pubout -out "$K/p"
"$T" credentials "$N" --seal "$(base64 -w0 "$K/p")" > "$K/cred"
no  "verpackter Zugang enthält kein Klartext-Passwort" grep -q "$pw" "$K/cred"
[ "$(jq -r .password_sealed "$K/cred" | base64 -d | openssl pkeyutl -decrypt -inkey "$K/k" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256)" = "$pw" ] && ok "Passwort auspacken" || bad "Passwort auspacken"

yes "Netz einschränken" "$T" allow "$N" 192.0.2.10
sleep 1
nope "fremdes Netz abgelehnt" "pg_hba.conf rejects" q verify-full "$pw" 'SELECT 1'
yes "Netz wieder öffnen" "$T" allow "$N" 127.0.0.0/8,172.16.0.0/12,192.168.0.0/16,10.0.0.0/8
sleep 1
yes "Passwort wechseln" "$T" rotate "$N"
nope "altes Passwort gilt nicht mehr" "password authentication failed" q verify-full "$pw" 'SELECT 1'
pw="$(cat "$B/$N/secret/password")"
yes "neues Passwort gilt" q verify-full "$pw" 'SELECT 1'

yes "sichern" "$T" backup --all
file="$("$T" backups "$N" | head -1)"
q verify-full "$pw" 'DELETE FROM t; CREATE TABLE neu(x int)' >/dev/null
no  "Zurückspielen ohne Bestätigung abgelehnt" "$T" restore "$N" "$file"
no  "Pfad als Dateiname abgelehnt" "$T" restore "$N" "../$file" --confirm "$N"
yes "zurückspielen" "$T" restore "$N" "$file" --confirm "$N"
[ "$(q verify-full "$pw" 'SELECT count(*) FROM t')" = 2 ] && ok "Daten sind wieder da" || bad "Daten sind wieder da"
nope "spätere Tabelle ist weg" "does not exist" q verify-full "$pw" 'SELECT * FROM neu'
yes "nach dem Zurückspielen schreiben" q verify-full "$pw" "INSERT INTO t VALUES (3,'[7,8,9]')"
# Das Verzeichnis der Sicherung steht am Anfang - es ist hier noch lesbar.
size="$(stat -c %s "$B/backups/$N/$file")"
head -c $((size - 40)) "$B/backups/$N/$file" > "$B/backups/$N/$N-halb.dump"
nope "abgeschnittene Sicherung abgelehnt" "beschädigt" "$T" restore "$N" "$N-halb.dump" --confirm "$N"
echo kaputt > "$B/backups/$N/$N-kaputt.dump"
no  "beschädigte Sicherung abgelehnt" "$T" restore "$N" "$N-kaputt.dump" --confirm "$N"
[ "$(q verify-full "$pw" 'SELECT count(*) FROM t')" = 3 ] && ok "Datenbank danach unverändert" || bad "Datenbank danach unverändert"

before="$(openssl x509 -in "$B/$N/tls/server.crt" -noout -serial)"
yes "Zertifikat: nichts zu tun" "$T" renew
[ "$before" = "$(openssl x509 -in "$B/$N/tls/server.crt" -noout -serial)" ] && ok "Zertifikat unverändert" || bad "Zertifikat unverändert"
yes "Zertifikat erneuern" "$T" renew --force
sleep 1
now="$(openssl s_client -starttls postgres -connect "127.0.0.1:$port" </dev/null 2>/dev/null | openssl x509 -noout -serial)"
[ -n "$now" ] && [ "$now" != "$before" ] && ok "neues Zertifikat ohne Neustart aktiv" || bad "neues Zertifikat ohne Neustart aktiv"

yes "zweite Datenbank" "$T" create "$N-2"
[ "$(jq -r .port "$B/$N-2/meta.json")" != "$port" ] && ok "eigener Port" || bad "eigener Port"
yes "anhalten" "$T" stop "$N"
nope "Passwort wechseln: angehalten" "läuft nicht" "$T" rotate "$N"
nope "zurückspielen: angehalten" "läuft nicht" "$T" restore "$N" "$file" --confirm "$N"
yes "Netze ändern geht auch angehalten" "$T" allow "$N" 127.0.0.0/8,172.16.0.0/12,192.168.0.0/16,10.0.0.0/8
yes "Nachtlauf mit angehaltener Datenbank" "$T" nightly
yes "starten" "$T" start "$N"
yes "Daten nach Neustart da" q verify-full "$pw" 'SELECT * FROM t'
no  "Löschen ohne Bestätigung abgelehnt" "$T" delete "$N"
yes "löschen" "$T" delete "$N" --confirm "$N"
[ -n "$(ls "$B/removed/$N-"*/data 2>/dev/null)" ] && ok "Daten liegen noch in removed/" || bad "Daten liegen noch in removed/"
yes "Name wieder frei" "$T" create "$N"
RIMPERIO_DB_IMAGE=localhost:1/gibtsnicht "$T" create fehlt >/dev/null 2>&1
[ ! -e "$B/fehlt" ] && ok "gescheitertes Anlegen räumt auf" || bad "gescheitertes Anlegen räumt auf"
exit $rc
