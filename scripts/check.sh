#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/check.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.11.30.12.00.00
# Beschreibung: Die Prüfungen aus .github/workflows/ci.yml lokal - vor jedem
#               Push laufen lassen, damit die CI nicht erst hinterher meckert.
#
#   scripts/check.sh            alles: Version, Backend, Agent, Frontend
#   scripts/check.sh version    nur einzelne Teile (mehrere möglich:
#   scripts/check.sh backend agent        version backend agent frontend)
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
[ ${#parts[@]} -eq 0 ] && parts=(version backend agent frontend)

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

check_frontend() {
    (
        cd server/frontend &&
        npm install --no-audit --no-fund --silent &&
        npm run build
    )
}

for p in "${parts[@]}"; do
    case "$p" in
        version|backend|agent|frontend) ;;
        *) echo "Unbekannter Teil: $p (version, backend, agent, frontend)"; exit 2 ;;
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
