#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/check.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.20.00.00
# Beschreibung: Die Prüfungen aus .github/workflows/ci.yml lokal - vor jedem
#               Push laufen lassen, damit die CI nicht erst hinterher meckert.
#
#   scripts/check.sh            alles: Version, Backend, Agent, Sicherheit, Cluster, ISO, Frontend
#   scripts/check.sh version    nur einzelne Teile (mehrere möglich: version backend
#   scripts/check.sh backend agent        agent security proxy openbao tpm cluster dbserver update iso frontend)
#
# agent: dazu ssh-harden des Hilfsskripts gegen einen echten sshd im
# Container (agent/installer/linux/test-ssh-harden.sh, braucht docker) und
# guest-agent unter apt und dnf (test-guest-agent.sh) und das Pi-hole-Update
# über Agent und sudo (test-pihole.sh).
#
# security: Compose-Regeln (scripts/security-check.py), die Aktionsliste des
# Host-Helfers, der Socket Proxy (proxy) gegen den echten Docker und die
# Einrichtung von OpenBao durch den Host-Helfer (openbao) gegen ein echtes,
# samt Wiederherstellungsschlüssel (2 von 3 entsperren, 1 Teil reicht nicht),
# und der Schlüssel am virtuellen TPM (tpm: swtpm + systemd-creds, als root).
#
# cluster: Syntax und shellcheck der Cluster-Skripte, die Tests der
# Failover-Entscheidung und - wenn docker da ist - das Compose-Overlay.
# dbserver: Syntax, shellcheck und rimperio-db.sh gegen echte PostgreSQL-
# Container (server/dbserver/tests/test-dbserver.sh, braucht docker und root).
# update: Syntax, shellcheck und der Rückfall von rimperio-update.sh an einem
# kleinen echten Stack (server/backend/scripts/tests/test-rimperio-update.sh,
# braucht docker und root). Dazu Angriffe auf den Update-Weg: mit hinterlegtem
# Schlüssel nur unterschriebene Releases (test-release-trust.sh).
# iso: Syntax und shellcheck der ISO-/Appliance-Skripte, Python-Syntax, Tests
# (Plattenauswahl, Web-Assistent), user-data als YAML. Das ISO selbst baut
# und bootet nur iso-release.yml (braucht ~4 GB Download und KVM).
#
# Nicht enthalten: MSI (braucht Windows) und Smoke (kompletter Stack per
# docker compose) - die laufen nur in der CI.
#
# frontend: prüft zuerst, ob das Handbuch in der Oberfläche zu docs/ passt
# (scripts/handbook.sh check; neu schreiben mit scripts/handbook.sh sync),
# dann die Tests (npm test) und der Build.
#
# Backend braucht Python 3.12 (wie die CI); unter 3.13 bauen asyncpg und
# pydantic-core nicht. Das Skript legt dafür eine eigene venv an
# (RIMPERIO_VENV, Vorgabe: /tmp/rimperio-venv).
# ---------------------------------------------------------------------------
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

parts=("$@")
[ ${#parts[@]} -eq 0 ] && parts=(version backend agent security cluster dbserver update iso frontend)

fail=()
step() { echo; echo "=== $1"; }

check_version() {
    bash scripts/version.sh check
}

check_backend() {
    local venv="${RIMPERIO_VENV:-/tmp/rimperio-venv}" py
    py="$(command -v python3.12 || true)"
    [ -n "$py" ] || { echo "python3.12 fehlt"; return 1; }
    [ -x "$venv/bin/python" ] || "$py" -m venv "$venv" || return 1
    "$venv/bin/pip" install -q -r server/backend/requirements.txt || return 1
    (
        cd server/backend &&
        "$venv/bin/python" -m compileall -q app &&
        "$venv/bin/python" -c "import app.main; print('backend import ok')" &&
        "$venv/bin/python" -m unittest discover -s tests || exit 1
        # Mit RIMPERIO_TEST_DATABASE_URL (Name endet auf _test) auch die Tests mit Datenbank.
        if [ -n "${RIMPERIO_TEST_DATABASE_URL:-}" ]; then
            "$venv/bin/python" -W ignore -m unittest discover -s tests/db
        else
            echo "(RIMPERIO_TEST_DATABASE_URL nicht gesetzt - Tests mit Datenbank übersprungen, die CI führt sie aus)"
        fi
    )
}

check_agent() {
    (
        cd agent &&
        go vet ./... &&
        CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build ./... &&
        CGO_ENABLED=0 GOOS=linux   GOARCH=amd64 go build ./... &&
        CGO_ENABLED=0 GOOS=linux   GOARCH=arm GOARM=6 go build ./... &&
        go test ./...
    ) || return 1
    local f
    for f in agent/installer/linux/install-agent.sh agent/logship/install-linux.sh server/setup.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
    done
    if command -v shellcheck >/dev/null; then
        shellcheck -S error agent/installer/linux/install-agent.sh agent/logship/install-linux.sh \
            agent/installer/linux/test-ssh-harden.sh agent/installer/linux/test-guest-agent.sh \
            agent/installer/linux/test-pihole.sh || return 1
    else
        echo "(shellcheck nicht installiert - übersprungen, die CI prüft es)"
    fi
    if docker info >/dev/null 2>&1; then
        bash agent/installer/linux/test-ssh-harden.sh || return 1
        bash agent/installer/linux/test-guest-agent.sh || return 1
        bash agent/installer/linux/test-pihole.sh || return 1
    else
        echo "(docker nicht da - SSH-Härtung, QEMU-Gastagent und Pi-hole im Container übersprungen, die CI prüft es)"
    fi
}

check_cluster() {
    local f
    for f in server/cluster/rimperio-cluster.sh server/cluster/pg-entry.sh \
             server/cluster/peer/link.sh server/cluster/tests/test_decide.sh \
             server/cluster/tests/test-openbao-cluster.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
    done
    if command -v shellcheck >/dev/null; then
        shellcheck -S error server/cluster/rimperio-cluster.sh server/cluster/pg-entry.sh \
            server/cluster/peer/link.sh server/cluster/tests/test_decide.sh \
            server/cluster/tests/test-openbao-cluster.sh || return 1
    else
        echo "(shellcheck nicht installiert - übersprungen, die CI prüft es)"
    fi
    bash server/cluster/tests/test_decide.sh || return 1
    if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
        DB_PASSWORD=x JWT_SECRET=x PUBLISH_IP=192.0.2.10 \
            docker compose --env-file /dev/null -f docker-compose.yml -f server/deploy/cluster.yml config -q \
            || { echo "Compose-Overlay server/deploy/cluster.yml ungültig"; return 1; }
        echo "Compose-Overlay ok"
    else
        echo "(docker compose nicht da - Overlay nicht geprüft, die CI prüft es)"
    fi
    # OpenBao-Verbund mit zwei echten OpenBao und dem echten Host-Helfer
    # (braucht Docker, Go und root bzw. sudo ohne Passwort).
    if command -v go >/dev/null && docker info >/dev/null 2>&1 \
            && { [ "$(id -u)" -eq 0 ] || sudo -n true 2>/dev/null; }; then
        bash server/cluster/tests/test-openbao-cluster.sh > "${TMPDIR:-/tmp}/rimperio-baocl.log" 2>&1 \
            || { grep -E "FEHLER|error" "${TMPDIR:-/tmp}/rimperio-baocl.log" | tail -20; echo "OpenBao-Verbund: Fehler (Log: ${TMPDIR:-/tmp}/rimperio-baocl.log)"; return 1; }
        echo "OpenBao-Verbund: $(grep -c '^ok' "${TMPDIR:-/tmp}/rimperio-baocl.log") ok"
    else
        echo "(Docker/Go/sudo fehlt - OpenBao-Verbund nicht geprüft, die CI prüft es)"
    fi
}

check_dbserver() {
    local f sudo=""
    for f in server/dbserver/rimperio-db.sh server/dbserver/tests/test-dbserver.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
    done
    if command -v shellcheck >/dev/null; then
        # UTF-8, sonst scheitert shellcheck an den Umlauten in seiner Ausgabe.
        LC_ALL=C.UTF-8 shellcheck -S error server/dbserver/rimperio-db.sh server/dbserver/tests/test-dbserver.sh || return 1
    else
        echo "(shellcheck nicht installiert - übersprungen, die CI prüft es)"
    fi
    if [ "$(id -u)" != 0 ]; then
        sudo -n true 2>/dev/null || { echo "(kein sudo - Prüfung mit echten Containern übersprungen)"; return 0; }
        sudo="sudo -n"
    fi
    docker info >/dev/null 2>&1 \
        || { echo "(docker nicht da - Prüfung mit echten Containern übersprungen, die CI prüft es)"; return 0; }
    $sudo bash server/dbserver/tests/test-dbserver.sh
}

check_update() {
    local f sudo=""
    for f in server/backend/scripts/rimperio-update.sh server/backend/scripts/rimperio-trust.sh scripts/rimperio-sign.sh \
             server/backend/scripts/tests/test-rimperio-update.sh server/backend/scripts/tests/test-release-trust.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
        if command -v shellcheck >/dev/null; then
            LC_ALL=C.UTF-8 shellcheck -S error "$f" || return 1
        fi
    done
    if [ "$(id -u)" != 0 ]; then
        sudo -n true 2>/dev/null || { echo "(kein sudo - Rückfall am echten Stack übersprungen)"; return 0; }
        sudo="sudo -n"
    fi
    $sudo env "PATH=$PATH" "CI=${CI:-}" bash server/backend/scripts/tests/test-release-trust.sh || return 1
    docker info >/dev/null 2>&1 \
        || { echo "(docker nicht da - Rückfall am echten Stack übersprungen, die CI prüft es)"; return 0; }
    $sudo bash server/backend/scripts/tests/test-rimperio-update.sh
}

check_iso() {
    local f
    for f in server/iso/build-iso.sh server/iso/test-iso.sh server/iso/appliance/rimperio-appliance.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
    done
    if command -v shellcheck >/dev/null; then
        shellcheck -S error server/iso/build-iso.sh server/iso/test-iso.sh \
            server/iso/appliance/rimperio-appliance.sh || return 1
    else
        echo "(shellcheck nicht installiert - übersprungen, die CI prüft es)"
    fi
    python3 - <<'PY' || return 1
import ast, sys
for f in ("server/iso/autoinstall/early.py", "server/iso/appliance/webwizard.py",
          "server/iso/appliance/restore_find.py"):
    ast.parse(open(f, encoding="utf-8").read(), f)
try:
    import yaml
except ImportError:
    print("(PyYAML fehlt - user-data nicht als YAML geprüft)")
    sys.exit(0)
doc = yaml.safe_load(open("server/iso/autoinstall/user-data", encoding="utf-8"))
ai = doc.get("autoinstall") or {}
assert ai.get("version") == 1, "autoinstall.version fehlt"
assert ai.get("interactive-sections") == ["network"], "nur das Netzwerk darf interaktiv sein"
assert "storage" not in ai, "storage setzt early.py"
for key in ("early-commands", "late-commands"):
    for cmd in ai.get(key) or []:
        # Subiquity nimmt nur Text oder Liste; "a: b" ohne Anfuehrung wird
        # in YAML zum Schluessel und die ganze Installation bricht ab.
        assert isinstance(cmd, (str, list)), f"{key}: kein Befehl, sondern {cmd!r}"
print("user-data ok")
PY
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s server/iso/tests || return 1
}

check_security() {
    command -v docker >/dev/null && docker compose version >/dev/null 2>&1 \
        || { echo "(docker compose nicht da - übersprungen, die CI prüft es)"; return 0; }
    python3 scripts/security-check.py || return 1
    (cd agent && go test -count=1 ./internal/hostd) || return 1
    check_proxy || return 1
    check_openbao || return 1
    check_tpm
}

# Schlüssel am (virtuellen) TPM: echtes systemd-creds mit swtpm - binden,
# lesen, an PCR 16 binden, PCR ändern: nicht mehr lesbar (bao_seal_test.go,
# TestBaoSealSwtpm). Braucht root (Host-Schlüssel von systemd-creds).
check_tpm() {
    local t
    for t in swtpm systemd-creds tpm2_pcrextend; do
        command -v "$t" >/dev/null || { echo "($t nicht da - übersprungen, die CI prüft es)"; return 0; }
    done
    local sudo=""
    if [ "$(id -u)" != 0 ]; then
        sudo -n true 2>/dev/null || { echo "(kein sudo - übersprungen)"; return 0; }
        sudo="sudo -n"
    fi
    local dir port=23210 rc=0 out
    dir="$(mktemp -d)"
    swtpm socket --tpm2 --tpmstate dir="$dir" --server type=tcp,port=$port --ctrl type=tcp,port=$((port + 1)) \
        --flags not-need-init,startup-clear --daemon --pid file="$dir/pid" || { rm -rf "$dir"; return 1; }
    if (cd agent && go test -c -o "$dir/hostd.test" ./internal/hostd); then
        out="$($sudo env RIMPERIO_TPM_TEST_DEVICE="swtpm:host=127.0.0.1,port=$port" "$dir/hostd.test" -test.run 'TestBaoSealSwtpm' -test.v 2>&1)" || rc=1
        echo "$out" | grep -E '^(--- |ok|FAIL|PASS|\s+bao_)'
        echo "$out" | grep -q -- '--- PASS: TestBaoSealSwtpm' || rc=1
    else
        rc=1
    fi
    kill "$(cat "$dir/pid" 2>/dev/null)" 2>/dev/null
    rm -rf "$dir"
    return $rc
}

# OpenBao wie im Stack (read-only, ohne Faehigkeiten, Konfiguration aus
# server/openbao) - und der Host-Helfer richtet es von Grund auf ein:
# init, entsperren, AppRole, verpackte secret_id, Root widerrufen
# (agent/internal/hostd/bao_test.go, TestBaoRealServer).
check_openbao() {
    command -v docker >/dev/null || { echo "(docker nicht da - übersprungen)"; return 0; }
    local name=rimperio-baotest port=28200 rc=0 i out
    out="$(mktemp)"
    docker rm -f "$name" >/dev/null 2>&1
    docker run -d --name "$name" --user openbao --read-only --cap-drop ALL \
        --security-opt no-new-privileges:true --tmpfs /openbao/file:uid=100,gid=1000,mode=0700 --tmpfs /tmp:mode=1777 -p "127.0.0.1:$port:8200" \
        -e BAO_RAFT_NODE_ID=rimperio-1 -e BAO_API_ADDR=http://127.0.0.1:8200 -e BAO_CLUSTER_ADDR=https://127.0.0.1:8201 \
        -v "$ROOT/server/openbao/rimperio.hcl:/openbao/config/rimperio.hcl:ro" \
        --entrypoint bao openbao/openbao:2 server -config=/openbao/config/rimperio.hcl >/dev/null || return 1
    # Zweiter Server für das Zurückspielen eines Snapshots (5c): mit Volume,
    # weil OpenBao dabei neu startet.
    docker rm -f "$name-b" >/dev/null 2>&1; docker volume rm "$name-b" >/dev/null 2>&1
    docker run -d --name "$name-b" --user openbao --read-only --cap-drop ALL \
        --security-opt no-new-privileges:true -v "$name-b:/openbao/file" --tmpfs /tmp:mode=1777 -p "127.0.0.1:$((port + 1)):8200" \
        -e BAO_RAFT_NODE_ID=rimperio-1 -e BAO_API_ADDR=http://127.0.0.1:8200 -e BAO_CLUSTER_ADDR=https://127.0.0.1:8201 \
        -v "$ROOT/server/openbao/rimperio.hcl:/openbao/config/rimperio.hcl:ro" \
        --entrypoint bao openbao/openbao:2 server -config=/openbao/config/rimperio.hcl >/dev/null || return 1
    for i in $(seq 1 30); do
        curl -fs -o /dev/null "http://127.0.0.1:$port/v1/sys/health?sealedcode=200&uninitcode=200" \
            && curl -fs -o /dev/null "http://127.0.0.1:$((port + 1))/v1/sys/health?sealedcode=200&uninitcode=200" && break
        sleep 1
    done
    (cd agent && RIMPERIO_BAO_TEST_ADDR="http://127.0.0.1:$port" RIMPERIO_BAO_TEST_ADDR2="http://127.0.0.1:$((port + 1))" \
        RIMPERIO_BAO_TEST_CONTAINER2="$name-b" go test -count=1 -run 'TestBao' -v ./internal/hostd) \
        > "$out" 2>&1 || rc=1
    # Ergebnisse - und bei einem Fehlschlag die Meldungen der Tests (sonst
    # stünde in der CI nur "--- FAIL" ohne Grund) und das Ende beider Server.
    grep -E '^(--- |ok|FAIL|PASS)' "$out"
    if [ "$rc" != 0 ]; then
        grep -E '_test\.go:[0-9]+:|^panic:' "$out" | head -n 40
        for c in "$name" "$name-b"; do echo "--- $c"; docker logs --tail 25 "$c" 2>&1; done
    fi
    docker rm -f "$name" "$name-b" >/dev/null 2>&1; docker volume rm "$name-b" >/dev/null 2>&1
    rm -f "$out"
    return $rc
}

# Der Socket Proxy mit den eigenen Regeln (server/docker-proxy) gegen den
# echten Docker: lesen und start/stop/restart ja - erzeugen, exec, Dateien
# aus Containern, Images, Bauen, Loeschen nein.
check_proxy() {
    command -v docker >/dev/null || { echo "(docker nicht da - übersprungen)"; return 0; }
    local name=rimperio-proxytest port=23750 rc=0 sock=/var/run/docker.sock
    docker rm -f "$name" "$name-target" >/dev/null 2>&1
    docker run -d --name "$name" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        --tmpfs /tmp --tmpfs /run -e DISABLE_IPV6=1 -p "127.0.0.1:$port:2375" \
        -v "$sock:/var/run/docker.sock:ro" \
        -v "$ROOT/server/docker-proxy/haproxy.cfg.template:/usr/local/etc/haproxy/haproxy.cfg.template:ro" \
        tecnativa/docker-socket-proxy:latest >/dev/null || return 1
    docker run -d --name "$name-target" alpine:3 sleep 600 >/dev/null || { docker rm -f "$name" >/dev/null; return 1; }
    local i
    for i in $(seq 1 30); do
        curl -fs "http://127.0.0.1:$port/_ping" >/dev/null 2>&1 && break
        sleep 1
    done
    expect() {   # <Code> <Methode> <Pfad>
        local got
        got="$(curl -s -o /dev/null -w '%{http_code}' -X "$2" -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$port$3")"
        if [ "$got" = "$1" ]; then echo "ok   $2 $3 -> $got"; else echo "FEHLER $2 $3 -> $got (erwartet $1)"; rc=1; fi
    }
    local t="$name-target"
    expect 200 GET /version
    expect 200 GET /containers/json
    expect 200 GET "/containers/$t/json"
    expect 200 GET "/containers/$t/logs?stdout=1&tail=5"
    expect 200 GET /images/json
    expect 200 GET /volumes
    expect 204 POST "/containers/$t/restart?t=1"
    expect 403 POST /containers/create
    expect 403 POST "/containers/$t/exec"
    expect 403 POST "/containers/$t/attach"
    expect 403 GET "/containers/$t/archive?path=/"
    expect 403 PUT "/containers/$t/archive?path=/"
    expect 403 GET "/containers/$t/export"
    expect 403 DELETE "/containers/$t?force=1"
    expect 403 POST "/containers/$t/update"
    expect 403 POST /images/create
    expect 403 GET /images/alpine:3/get
    expect 403 POST /images/prune
    expect 403 POST /build
    expect 403 POST /volumes/create
    expect 403 POST /networks/create
    expect 403 POST /swarm/init
    expect 403 POST /plugins/pull
    expect 403 GET /v1.43/libpod/info
    expect 403 POST "/v1.43/containers/$t/exec"
    docker rm -f "$name" "$name-target" >/dev/null 2>&1
    return $rc
}

check_frontend() {
    bash scripts/handbook.sh check || return 1
    (
        cd server/frontend &&
        npm test &&
        npm ci --no-audit --no-fund --silent &&
        npm run build
    )
}

for p in "${parts[@]}"; do
    case "$p" in
        version|backend|agent|security|proxy|openbao|tpm|cluster|dbserver|update|iso|frontend) ;;
        *) echo "Unbekannter Teil: $p (version, backend, agent, security, proxy, openbao, tpm, cluster, dbserver, update, iso, frontend)"; exit 2 ;;
    esac
    step "$p"
    "check_$p" || fail+=("$p")
done

echo
if [ ${#fail[@]} -gt 0 ]; then
    echo "FEHLER in: ${fail[*]}"
    exit 1
fi
echo "Alles ok (${parts[*]})."
