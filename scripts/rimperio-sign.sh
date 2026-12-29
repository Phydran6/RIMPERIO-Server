#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/rimperio-sign.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.29.12.00.00
# Beschreibung: Releases auf dem EIGENEN Rechner freigeben und unterschreiben.
#               Erst danach nimmt ein Server mit hinterlegtem Schlüssel
#               (rimperio-trust.sh) das Release an.
#
#   rimperio-sign.sh keygen           Schlüssel anlegen (einmal)
#   rimperio-sign.sh keygen --token   dito auf einem Sicherheitsschlüssel (FIDO2)
#   rimperio-sign.sh key              öffentlichen Schlüssel und Fingerabdruck zeigen
#   rimperio-sign.sh server [v0.94.0] Server-Release prüfen und unterschreiben
#   rimperio-sign.sh mdm [mdm-v1.2.3] RIMPERIO-MDM-Release (Handy-App) dito
#
# Läuft unter Linux, macOS und in der Git Bash unter Windows. Braucht git,
# ssh-keygen und gh (GitHub CLI, "gh auth login").
#
# WICHTIG: Diese Datei EINMAL aus dem Repository an einen festen Ort kopieren
# (~/.rimperio-sign/) und von dort starten - nie direkt aus einem Klon. Sonst
# könnte, wer das Repository verändert, auch diese Prüfung verändern. Und nie
# in der CI, nie auf dem RIMPERIO-Server und nie in einer KI-Sitzung starten.
#
# Was vor der Unterschrift geprüft wird:
#   1. Tag, VERSION und main passen zusammen
#   2. was sich seit der letzten Unterschrift geändert hat (zum Durchsehen)
#   3. die Programme im Release stammen aus dem Workflow dieses Repositorys und
#      genau diesem Commit (Herkunftsnachweis von GitHub, gh attestation)
# ---------------------------------------------------------------------------
set -euo pipefail

HOME_DIR="${RIMPERIO_SIGN_HOME:-$HOME/.rimperio-sign}"
KEY="$HOME_DIR/release_key"
NS="rimperio-release"
OWNER="Phydran6"
AGENT_FILES="rimperio-agent.exe rimperio-tray.exe rimperio-agent.msi
rimperio-agent-linux-amd64 rimperio-agent-linux-arm64 rimperio-agent-linux-armv7 rimperio-agent-linux-armv6"

die() { echo "Fehler: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "$1 fehlt${2:+ ($2)}."; }
sum() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | awk '{print $1}'; }
ask() { local a; read -r -p "$1 " a </dev/tty || a=""; [ "$a" = "$2" ]; }

cmd_keygen() {
    need ssh-keygen
    mkdir -p "$HOME_DIR"; chmod 700 "$HOME_DIR"
    [ ! -e "$KEY" ] || die "Es gibt schon einen Schlüssel: $KEY"
    echo "Bitte eine lange Passphrase wählen (z. B. fünf Wörter) und im Passwortmanager ablegen."
    if [ "${1:-}" = "--token" ]; then
        ssh-keygen -t ed25519-sk -O verify-required -C rimperio-release -f "$KEY"
    else
        ssh-keygen -t ed25519 -a 200 -C rimperio-release -f "$KEY"
        # Leere Passphrase? Dann ließe sich der Schlüssel ohne Rückfrage lesen.
        if ssh-keygen -y -P "" -f "$KEY" >/dev/null 2>&1; then
            rm -f "$KEY" "$KEY.pub"
            die "Ohne Passphrase geht es nicht - wer die Datei kopiert, könnte sonst sofort unterschreiben."
        fi
    fi
    echo; cmd_key
    echo
    echo "Jetzt $KEY auf zwei USB-Sticks sichern und getrennt aufbewahren. Nie in die Cloud, nie auf GitHub."
}

cmd_key() {
    [ -f "$KEY.pub" ] || die "Noch kein Schlüssel - zuerst: rimperio-sign.sh keygen"
    echo "Fingerabdruck: $(ssh-keygen -lf "$KEY.pub" | awk '{print $2}')"
    echo "Auf jedem RIMPERIO-Server einmal ausführen:"
    echo "  sudo bash /opt/rimperio/server/backend/scripts/rimperio-trust.sh add \"$(cat "$KEY.pub")\""
}

# Unterschreiben und sofort selbst gegenprüfen.
sign_manifest() {  # sign_manifest DATEI
    local signers="$1.signers"
    rm -f "$1.sig"
    ssh-keygen -Y sign -f "$KEY" -n "$NS" "$1" || die "Nicht unterschrieben."
    printf '%s namespaces="%s" %s\n' "$NS" "$NS" "$(cat "$KEY.pub")" > "$signers"
    ssh-keygen -Y verify -f "$signers" -I "$NS" -n "$NS" -s "$1.sig" < "$1" >/dev/null \
        || die "Die eigene Unterschrift lässt sich nicht prüfen."
    rm -f "$signers"
}

cmd_release() {  # cmd_release server|mdm [TAG]
    local what="$1" tag="${2:-}" repo workflow product pattern ver commit tree last work git f files a
    if [ "$what" = server ]; then
        repo="$OWNER/RIMPERIO-Server"; workflow=agent-release.yml; product=rimperio-server
        pattern='^v[0-9]{1,3}\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$'
    else
        repo="$OWNER/RIMPERIO-App"; workflow=ci.yml; product=rimperio-mdm
        pattern='^mdm-v[0-9]+\.[0-9]+\.[0-9]+$'
    fi
    need git; need ssh-keygen; need gh "https://cli.github.com"
    [ -f "$KEY" ] || die "Kein Schlüssel - zuerst: rimperio-sign.sh keygen"
    git="$HOME_DIR/$product.git"
    [ -d "$git" ] || git clone --quiet --mirror "https://github.com/$repo.git" "$git"
    git -C "$git" fetch --quiet --prune --force origin '+refs/*:refs/*'
    [ -n "$tag" ] || tag="$(git -C "$git" tag -l | grep -E "$pattern" | grep -v -- '-[^v]*$' | sort -V | tail -n1 || true)"
    [ -n "$tag" ] || tag="$(git -C "$git" tag -l | grep -E "$pattern" | sort -V | tail -n1 || true)"
    [[ "$tag" =~ $pattern ]] || die "Ungültiges Tag: ${tag:-keins gefunden}"
    commit="$(git -C "$git" rev-parse --verify --quiet "refs/tags/$tag^{commit}")" || die "Tag $tag gibt es nicht."
    tree="$(git -C "$git" rev-parse "$commit^{tree}")"

    # 1. passt alles zusammen?
    if [ "$what" = server ]; then ver="$(git -C "$git" show "$commit:VERSION" | tr -d '[:space:]')"
    else ver="$(git -C "$git" show "$commit:android-agent/agent.properties" | sed -n 's/^version=//p' | tr -d '[:space:]')"; fi
    [ "${tag##*v}" = "$ver" ] || die "Tag $tag, aber im Code steht Version $ver."
    git -C "$git" merge-base --is-ancestor "$commit" refs/heads/main || die "$tag liegt nicht auf main."

    # 2. was ist neu?
    last="$(cat "$HOME_DIR/last-$product" 2>/dev/null || true)"
    echo "== $repo $tag (Commit ${commit:0:12})"
    if [ -n "$last" ] && git -C "$git" merge-base --is-ancestor "$last" "$commit" 2>/dev/null; then
        echo; echo "-- Änderungen seit deiner letzten Unterschrift (${last:0:12}):"
        git -C "$git" log --no-merges --format='   %h %an: %s' "$last..$commit"
        echo; echo "-- Davon besonders heikel (Updates, Rechte, Schwachstellen, Workflows, Abhängigkeiten):"
        git -C "$git" diff --stat "$last" "$commit" -- .github scripts install.sh docker-compose.yml \
            server/backend/scripts server/cluster agent/hostd agent/internal/hostd agent/installer '*requirements*.txt' \
            '*package-lock.json' '*go.mod' '*go.sum' '*vuln*' '*advisor*' '*selfupdate*' '*agentupdate*' '*releasetrust*' \
            '*updater*' '*auth*' '*tenancy*' '*.gradle*' '*Dockerfile*' | sed 's/^/  /'
        echo; echo "   Im Browser: https://github.com/$repo/compare/${last:0:12}...${commit:0:12}"
        if ask "Alle Unterschiede hier zeigen? (ja/nein)" ja; then git -C "$git" diff "$last" "$commit" | ${PAGER:-less}; fi
    else
        echo; echo "-- Erste Unterschrift (oder die letzte liegt nicht davor). Bitte den Stand durchsehen:"
        echo "   https://github.com/$repo/tree/$commit"
    fi

    # 3. die Programme
    work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
    echo; echo "-- Lade und prüfe die Programme …"
    if [ "$what" = server ]; then files="$AGENT_FILES"; else files="rimperio-mdm-$ver.apk"; fi
    for f in $files; do
        gh release download "$tag" -R "$repo" -p "$f" -D "$work" >/dev/null 2>&1 \
            || die "$f fehlt im Release $tag. Wird es noch gebaut? In ein paar Minuten erneut versuchen."
        gh attestation verify "$work/$f" -R "$repo" --signer-workflow "$repo/.github/workflows/$workflow" \
            --source-digest "$commit" --deny-self-hosted-runners >/dev/null \
            || die "$f: kein gültiger Herkunftsnachweis für diesen Commit. NICHT unterschreiben - Release ansehen."
        echo "   ok  $f"
    done

    {
        echo "rimperio-release 1"
        echo "product $product"
        echo "version $ver"
        echo "commit $commit"
        echo "tree $tree"
        for f in $files; do echo "file $(sum "$work/$f") $f"; done
        if [ "$what" = server ]; then
            for a in agent/installer/linux/install-agent.sh agent/installer/windows/install-agent.ps1 server/dbserver/rimperio-db.sh; do
                git -C "$git" show "$commit:$a" > "$work/${a##*/}"
                echo "file $(sum "$work/${a##*/}") ${a##*/}"
            done
        fi
    } > "$work/release-manifest.txt"
    echo; echo "-- Das wird unterschrieben:"; sed 's/^/   /' "$work/release-manifest.txt"; echo
    ask "Durchgesehen und freigeben? Dann $ver eintippen:" "$ver" || die "Abgebrochen, nichts unterschrieben."

    sign_manifest "$work/release-manifest.txt"
    gh release upload "$tag" -R "$repo" --clobber "$work/release-manifest.txt" "$work/release-manifest.txt.sig"
    echo "$commit" > "$HOME_DIR/last-$product"
    echo "Fertig. Server mit deinem Schlüssel nehmen $tag jetzt an."
}

# Nur eingelesen (Tests)? Dann hier Schluss.
[[ "${BASH_SOURCE[0]}" == "$0" ]] || return 0

case "${1:-}" in
    keygen) cmd_keygen "${2:-}" ;;
    key)    cmd_key ;;
    server|mdm) cmd_release "$1" "${2:-}" ;;
    *) sed -n 's/^#   rimperio-sign.sh/  rimperio-sign.sh/p' "$0"; exit 2 ;;
esac
