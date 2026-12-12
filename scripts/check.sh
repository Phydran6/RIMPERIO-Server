#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/check.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.12.14.00.00
# Beschreibung: Die Prüfungen aus .github/workflows/ci.yml lokal - vor jedem
#               Push laufen lassen, damit die CI nicht erst hinterher meckert.
#
#   scripts/check.sh            alles: Version, Backend, Agent, Cluster, Frontend
#   scripts/check.sh version    nur einzelne Teile (mehrere möglich:
#   scripts/check.sh backend agent        version backend agent cluster frontend)
#
# cluster: Syntax und shellcheck der Cluster-Skripte, die Tests der
# Failover-Entscheidung und - wenn docker da ist - das Compose-Overlay.
#
# Nicht enthalten: MSI (braucht Windows) und Smoke (kompletter Stack per
# docker compose) - die laufen nur in der CI.
#
# Backend braucht Python 3.12 (wie die CI); unter 3.13 bauen asyncpg und
# pydantic-core nicht. Das Skript legt dafür eine eigene venv an
# (RIMPERIO_VENV, Vorgabe: /tmp/rimperio-venv).
# ---------------------------------------------------------------------------
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

parts=("$@")
[ ${#parts[@]} -eq 0 ] && parts=(version backend agent cluster frontend)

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
        "$venv/bin/python" -m unittest discover -s tests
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
        shellcheck -S error agent/installer/linux/install-agent.sh agent/logship/install-linux.sh
    else
        echo "(shellcheck nicht installiert - übersprungen, die CI prüft es)"
    fi
}

check_cluster() {
    local f
    for f in server/cluster/rimperio-cluster.sh server/cluster/pg-entry.sh \
             server/cluster/peer/link.sh server/cluster/tests/test_decide.sh; do
        bash -n "$f" || { echo "Syntaxfehler in $f"; return 1; }
    done
    if command -v shellcheck >/dev/null; then
        shellcheck -S error server/cluster/rimperio-cluster.sh server/cluster/pg-entry.sh \
            server/cluster/peer/link.sh server/cluster/tests/test_decide.sh || return 1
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
}

check_frontend() {
    (
        cd server/frontend &&
        npm install --no-audit --no-fund --silent &&
        npm run build
    )
}

for p in "${parts[@]}"; do
    case "$p" in
        version|backend|agent|cluster|frontend) ;;
        *) echo "Unbekannter Teil: $p (version, backend, agent, cluster, frontend)"; exit 2 ;;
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
