#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/backend/scripts/tests/test-rimperio-update.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.27.00.23.40
# Beschreibung: Prüft den Rückfall von rimperio-update.sh an einem kleinen,
#               echten Stack (PostgreSQL + Attrappe des Backends) mit echtem git.
#
# Grundregel: nie der alte Stand auf der neuen Datenbank. Die Attrappe baut wie
# das echte Backend beim Start die Datenbank um (v2 benennt eine Spalte um und
# legt eine Tabelle mit Fremdschlüssel an). Startet v1 auf einer umgebauten
# Datenbank, schreibt es das in die Datei "vorfall".
#
# Braucht docker (mit Compose), git und root bzw. sudo ohne Passwort.
#   SCRIPT=/pfad/rimperio-update.sh  prüft ein anderes Skript (z. B. ein altes)
# ---------------------------------------------------------------------------
set -uo pipefail

if [ "$(id -u)" -ne 0 ]; then
    exec sudo -n env "PATH=$PATH" ${SCRIPT:+"SCRIPT=$SCRIPT"} bash "$0" "$@"
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${SCRIPT:-$HERE/../rimperio-update.sh}"
W="$(mktemp -d)"
PROJECT="rimperio-updtest-$$"
IMAGE="$PROJECT-backend:local"
export HOME="$W/home" COMPOSE_PROJECT_NAME="$PROJECT" RIMPERIO_HEALTH_TIMEOUT=15
export GIT_CONFIG_NOSYSTEM=1
export WORK="$W" REAL_GIT; REAL_GIT="$(command -v git)"
DIR="$W/rimperio" OUT="$W/out.log"
mkdir -p "$HOME" "$W/bin" "$W/repo"
FAILED=0 PASSED=0

down() { [ -f "$DIR/docker-compose.yml" ] && (cd "$DIR" && docker compose down -v --remove-orphans -t 1) >/dev/null 2>&1; }
trap 'down; docker image rm -f "$IMAGE" >/dev/null 2>&1; rm -rf "$W"' EXIT

ok()   { PASSED=$((PASSED + 1)); echo "ok      $1"; }
bad()  { FAILED=$((FAILED + 1)); echo "FEHLER  $1"; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (erwartet: '$3', ist: '$2')"; fi; }
sql()  { (cd "$DIR" && docker compose exec -T postgres psql -X -U rimperio -d rimperio -tAc "$1" 2>&1 </dev/null); }
state() { sed -n "s/^  \"$1\": \"\\{0,1\\}\\([^\",]*\\).*/\\1/p" "$DIR/data/update-state.json"; }
incident() { [ -s "$W/share/vorfall" ] && echo ja || echo nein; }
running() { (cd "$DIR" && docker compose exec -T backend cat /version 2>/dev/null </dev/null); }

# --- Nachgestellte Werkzeuge ------------------------------------------------
# curl: die Gesundheitsprüfung - fragt die Attrappe statt Port 80.
cat > "$W/bin/curl" <<'S'
#!/bin/bash
cd "$WORK/rimperio" && docker compose exec -T backend test -f /tmp/gesund </dev/null
S
# git fetch läuft nach der Sicherung: hier kommt noch ein Log herein.
cat > "$W/bin/git" <<'S'
#!/bin/bash
case " $* " in *" fetch "*)
    (cd "$WORK/rimperio" && docker compose exec -T postgres psql -U rimperio -d rimperio -qc \
        "INSERT INTO logs (text) VALUES ('nach der Sicherung')" </dev/null >/dev/null 2>&1) ;;
esac
exec "$REAL_GIT" "$@"
S
chmod +x "$W/bin/"*

# --- Die Versionen im Repository --------------------------------------------
cat > "$W/repo/docker-compose.yml" <<S
services:
  postgres:
    image: postgres:16-alpine
    restart: unless-stopped
    environment: {POSTGRES_USER: rimperio, POSTGRES_DB: rimperio, POSTGRES_PASSWORD: x}
    volumes: ["db:/var/lib/postgresql/data"]
    healthcheck: {test: "pg_isready -h 127.0.0.1 -U rimperio", interval: 1s, retries: 60}
  backend:
    build: ./backend
    image: $IMAGE
    restart: unless-stopped
    stop_grace_period: 1s
    volumes: ["$W/share:/share"]
    depends_on: {postgres: {condition: service_healthy}}
volumes: {db: {}}
S
mkdir -p "$W/repo/backend" "$W/share"
cat > "$W/repo/backend/Dockerfile" <<'S'
FROM postgres:16-alpine
COPY version start.sh /
ENTRYPOINT ["sh", "/start.sh"]
S
commit() { "$REAL_GIT" -C "$W/repo" add -A && "$REAL_GIT" -C "$W/repo" -c user.name=t -c user.email=t@example.invalid commit -qm "$1" && "$REAL_GIT" -C "$W/repo" tag "$1"; }
version() { echo "$1" > "$W/repo/VERSION"; echo "$1" > "$W/repo/backend/version"; }

"$REAL_GIT" init -q -b main "$W/repo"
version 1.0.0
cat > "$W/repo/backend/start.sh" <<'S'
export PGPASSWORD=x
q() { psql -h postgres -U rimperio -d rimperio -v ON_ERROR_STOP=1 -qtAc "$1"; }
q "CREATE TABLE IF NOT EXISTS logs (id serial PRIMARY KEY, text text)"
q "SELECT text FROM logs LIMIT 1" >/dev/null || echo "v1 auf umgebauter Datenbank" >> /share/vorfall
touch /tmp/gesund
trap 'exit 0' TERM
while :; do sleep 1; done
S
commit v1

# v2 läuft, v2kaputt baut die Datenbank um und antwortet dann nie.
v2() {
    cat > "$W/repo/backend/start.sh" <<S
export PGPASSWORD=x
psql -h postgres -U rimperio -d rimperio -v ON_ERROR_STOP=1 -q <<'Q'
DO \$\$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='logs' AND column_name='text') THEN
    ALTER TABLE logs RENAME COLUMN text TO inhalt;
    CREATE TABLE notizen (log_id int REFERENCES logs(id));
    INSERT INTO notizen SELECT min(id) FROM logs;
  END IF;
END \$\$;
Q
$1
trap 'exit 0' TERM
while :; do sleep 1; done
S
}
version 2.0.0; v2 "touch /tmp/gesund"; commit v2
version 2.0.1; v2 ":"; commit v2kaputt
version 2.0.2; echo "RUN exit 1" >> "$W/repo/backend/Dockerfile"; commit v2baufehler
# Baut, aber der Start scheitert, bevor das neue Backend läuft.
version 2.0.3; sed -i '$d' "$W/repo/backend/Dockerfile"
sed -i 's/^volumes: .*/  extra: {image: "postgres:16-alpine", network_mode: "container:gibt-es-nicht"}\n&/; s/^    depends_on: .*/    depends_on: {extra: {condition: service_started}, postgres: {condition: service_healthy}}/' "$W/repo/docker-compose.yml"
commit v2startfehler

fresh() {  # frische Installation mit v1 und einem Log
    down; rm -rf "$DIR" "$DIR-backups"; rm -f "$W/share/vorfall"
    "$REAL_GIT" clone -q -b v1 "$W/repo" "$DIR" 2>/dev/null
    (cd "$DIR" && docker compose up -d --build) >"$OUT" 2>&1 || { cat "$OUT"; echo "Stack startet nicht"; exit 1; }
    local _; for _ in $(seq 60); do "$W/bin/curl" 2>/dev/null && break; sleep 1; done
    sql "INSERT INTO logs (text) VALUES ('vorher')" >/dev/null
}
run() { PATH="$W/bin:$PATH" bash "$SCRIPT" "$@" --dir "$DIR" --repo "$W/repo" >"$OUT" 2>&1; }

echo "--- Neuer Stand antwortet nicht, Abzug da"
fresh; run apply --ref v2kaputt; is "Lauf meldet Fehlschlag" $? 1
sleep 2
is "alter Stand lief nie auf der neuen Datenbank" "$(incident)" nein
is "alter Stand läuft" "$(running)" 1.0.0
is "Daten von vor dem Update" "$(sql 'SELECT text FROM logs')" vorher
is "nichts vom neuen Stand übrig" "$(sql "SELECT to_regclass('notizen') IS NULL")" t
is "gemeldet als zurückgesetzt" "$(state rolled_back)" true

echo "--- Neuer Stand antwortet nicht, kein Abzug"
fresh; run apply --ref v2kaputt --no-db-backup; is "Lauf meldet Fehlschlag" $? 1
sleep 2
is "alter Stand lief nie auf der neuen Datenbank" "$(incident)" nein
is "neuer Stand bleibt stehen" "$(running)" 2.0.1
is "nicht als zurückgesetzt gemeldet" "$(state rolled_back)" false
is "Grund genannt" "$(grep -c 'keinen Datenbank-Abzug' "$DIR/data/update-state.json")" 1

echo "--- Bauen scheitert: neuer Stand nie gestartet"
fresh; run apply --ref v2baufehler; is "Lauf meldet Fehlschlag" $? 1
is "alter Stand läuft" "$(running)" 1.0.0
is "Logs seit der Sicherung bleiben" "$(sql "SELECT count(*) FROM logs WHERE text = 'nach der Sicherung'")" 1

echo "--- Start scheitert, bevor das neue Backend läuft"
fresh; run apply --ref v2startfehler --no-db-backup; is "Lauf meldet Fehlschlag" $? 1
is "alter Stand läuft" "$(running)" 1.0.0
is "alter Stand lief nie auf der neuen Datenbank" "$(incident)" nein

echo "--- Holen scheitert"
fresh; run apply --ref gibt-es-nicht; is "Lauf meldet Fehlschlag" $? 1
is "alter Stand läuft" "$(running)" 1.0.0
is "Logs seit der Sicherung bleiben" "$(sql "SELECT count(*) FROM logs WHERE text = 'nach der Sicherung'")" 1

echo "--- Update gelingt, danach von Hand zurück"
fresh; mkdir -m 755 "$DIR-backups"; run apply --ref v2; is "Update gelingt" $? 0
is "Sicherungen nur für root lesbar" "$(stat -c %a "$DIR-backups")" 700
is "neuer Stand läuft" "$(running)" 2.0.0
B="$(ls "$DIR-backups")"; cp "$DIR-backups/$B/database.sql.gz" "$W/gut.gz"

# Kaputter Abzug: einmal abgeschnitten, einmal mit falschem SQL am Ende.
for art in abgeschnitten SQL-Fehler; do
    if [ "$art" = abgeschnitten ]; then head -c 400 "$W/gut.gz" > "$DIR-backups/$B/database.sql.gz"
    else { gunzip -c "$W/gut.gz"; echo "SELECT * FROM gibt_es_nicht;"; } | gzip > "$DIR-backups/$B/database.sql.gz"; fi
    run rollback; is "Abzug $art: Lauf meldet Fehlschlag" $? 1
    sleep 2
    is "Abzug $art: alter Stand lief nie auf der neuen Datenbank" "$(incident)" nein
    is "Abzug $art: neuer Stand läuft weiter" "$(running)" 2.0.0
    is "Abzug $art: Datenbank unverändert" "$(sql 'SELECT count(*) FROM logs JOIN notizen ON log_id = id WHERE inhalt IS NOT NULL')" 1
done
cp "$W/gut.gz" "$DIR-backups/$B/database.sql.gz"
run rollback; is "Rückfall von Hand gelingt" $? 0
sleep 2
is "alter Stand lief nie auf der neuen Datenbank" "$(incident)" nein
is "alter Stand läuft" "$(running)" 1.0.0
is "Daten von vor dem Update" "$(sql 'SELECT text FROM logs')" vorher

echo
echo "$PASSED ok, $FAILED Fehler"
if [ "$FAILED" -ne 0 ]; then echo "Letzte Ausgabe:"; tail -n 40 "$OUT"; exit 1; fi
