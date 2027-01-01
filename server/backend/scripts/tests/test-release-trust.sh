#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/backend/scripts/tests/test-release-trust.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.20.00.00
# Beschreibung: Angriffe auf den Update-Weg: Mit hinterlegtem Schlüssel darf
#               rimperio-update.sh nur unterschriebene Stände holen. Echtes
#               git und ssh-keygen, Releases aus einem Ordner (file://), kein
#               Docker. Braucht root (rimperio-trust.sh). Der zweite Teil
#               gibt mit einem Passkey frei (echter Host-Helfer, der Passkey
#               selbst ist nachgebaut); ohne Go nur außerhalb der CI ausgelassen.
# ---------------------------------------------------------------------------
set -uo pipefail
[ "$(id -u)" -eq 0 ] || exec sudo -n env "PATH=$PATH" bash "$0" "$@"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
REAL_HOME="$HOME"
export HOME="$W/home" RIMPERIO_TRUST_DIR="$W/etc" RIMPERIO_RELEASE_BASE="file://$W/releases" GIT_CONFIG_NOSYSTEM=1
mkdir -p "$HOME" "$W/releases"
FAILED=0 PASSED=0
is() { if [ "$2" = "$3" ]; then PASSED=$((PASSED+1)); echo "ok      $1"; else FAILED=$((FAILED+1)); echo "FEHLER  $1 (erwartet '$3', ist '$2')"; cat "$W/out"; fi; }

R="$W/repo" D="$W/rimperio"
g() { git -C "$R" -c user.name=t -c user.email=t@example.invalid "$@"; }
git init -q -b main "$R"
commit() { echo "$1" > "$R/VERSION"; echo "${2:-$1}" > "$R/code"; touch "$R/docker-compose.yml"; g add -A; g commit -qm "$1"; }
release() { commit "$1" "${2:-}"; g tag -f "v$1" >/dev/null; }
ssh-keygen -q -t ed25519 -N "" -f "$W/key"; ssh-keygen -q -t ed25519 -N "" -f "$W/fremd"

# Unterschreiben mit derselben Funktion wie rimperio-sign.sh
sign() {  # sign VERSION [SCHLÜSSEL] [PRODUKT]
    local c d="$W/releases/v$1"; mkdir -p "$d"; c="$(g rev-parse "v$1^{commit}")"
    printf 'rimperio-release 1\nproduct %s\nversion %s\ncommit %s\ntree %s\n' "${3:-rimperio-server}" "$1" "$c" "$(g rev-parse "$c^{tree}")" > "$d/release-manifest.txt"
    # shellcheck disable=SC1091
    ( source "$ROOT/scripts/rimperio-sign.sh"; KEY="${2:-$W/key}"; sign_manifest "$d/release-manifest.txt" ) >/dev/null 2>&1
}
fetch() { bash -c 'source "$1/server/backend/scripts/rimperio-update.sh" apply --dir "$2" --repo "$3" "${@:4}"; mkdir -p "$DATA_DIR"; fetch_sources; rc=$?; echo "$VERIFY_ERROR"; exit $rc' _ "$ROOT" "$D" "$R" "$@" >"$W/out" 2>&1; }
trust() { bash "$ROOT/server/backend/scripts/rimperio-trust.sh" "$@" >"$W/out" 2>&1; }
code() { cat "$D/code"; }

release 1.0.0; git clone -q "$R" "$D"
release 1.1.0

echo "--- Ohne Schlüssel wie bisher"
fetch; is "folgt main" "$?:$(code)" "0:1.1.0"
git -C "$D" reset -q --hard v1.0.0

echo "--- Schlüssel hinterlegen"
trust add "$(cat "$W/key")"; is "geheimer Schlüssel abgelehnt" $? 1
[ -e "$W/etc/allowed_signers" ]; is "nichts hinterlegt" $? 1
trust add "$W/key.pub"; is "öffentlicher Schlüssel angenommen" $? 0

echo "--- Angriffe"
fetch --ref v1.1.0; is "ohne Unterschrift abgelehnt" "$?:$(code)" "3:1.0.0"
sign 1.1.0 "$W/fremd"; fetch --ref v1.1.0; is "fremder Schlüssel abgelehnt" "$?:$(code)" "3:1.0.0"
sign 1.1.0 "$W/key" rimperio-mdm; fetch --ref v1.1.0; is "Manifest eines anderen Produkts abgelehnt" "$?:$(code)" "3:1.0.0"
sign 1.1.0; echo "file 00 böse" >> "$W/releases/v1.1.0/release-manifest.txt"
fetch --ref v1.1.0; is "verändertes Manifest abgelehnt" "$?:$(code)" "3:1.0.0"
sign 1.1.0; fetch --ref main; is "unterschriebener Commit über den Zweig geht" "$?:$(code)" "0:1.1.0"
is "Manifest abgelegt" "$(sed -n 's/^version //p' "$W/etc/manifests/1.1.0.txt")" 1.1.0
commit 1.1.0 "böse"; fetch --ref main; is "neuer Commit auf main abgelehnt" "$?:$(code)" "3:1.1.0"
g tag -f v1.1.0 >/dev/null; fetch --ref v1.1.0; is "verschobenes Tag abgelehnt" "$?:$(code)" "3:1.1.0"
fetch --ref "$(g rev-parse HEAD)"; is "roher Commit abgelehnt" "$?:$(code)" "3:1.1.0"
release 9.9.9 "böse"; mkdir -p "$W/releases/v9.9.9"; cp "$W/releases/v1.1.0/"* "$W/releases/v9.9.9/"
fetch --ref v9.9.9; is "Unterschrift eines anderen Releases abgelehnt" "$?:$(code)" "3:1.1.0"

echo "--- Neuestes unterschriebenes Release, kein Rückschritt"
g tag -d v9.9.9 >/dev/null; release 1.2.0; sign 1.2.0; release 1.3.0
fetch; is "nimmt 1.2.0, übergeht das nicht unterschriebene 1.3.0" "$?:$(code)" "0:1.2.0"
release 1.1.5; sign 1.1.5; fetch --ref v1.1.5; is "älteres Release abgelehnt" "$?:$(code)" "3:1.2.0"
fetch --ref v1.1.5 --allow-downgrade; is "älteres Release nur ausdrücklich" "$?:$(code)" "0:1.1.5"
release 1.4.0-rc.1; sign 1.4.0-rc.1; fetch --ref v1.4.0-rc.1; is "Vorabversion ausdrücklich" "$?:$(code)" "0:1.4.0-rc.1"
release 1.4.0; sign 1.4.0; fetch; is "danach die fertige" "$?:$(code)" "0:1.4.0"
fetch --ref v1.4.0-rc.1; is "zurück zur Vorabversion abgelehnt" "$?:$(code)" "3:1.4.0"

echo "--- Installation ohne Git"
rm -rf "$D/.git"; release 1.5.0; fetch --ref v1.5.0; is "Klon: ohne Unterschrift abgelehnt" "$?:$(code)" "3:1.4.0"
sign 1.5.0; fetch; is "Klon: unterschrieben" "$?:$(code)" "0:1.5.0"

echo "--- Schlüssel wechseln"
trust remove SHA256:gibtesnicht; is "unbekannter Fingerabdruck" $? 1
OLD="$(ssh-keygen -lf "$W/key.pub" | awk '{print $2}')"
trust remove "$OLD"; is "letzter Schlüssel bleibt" $? 1
trust add "$W/fremd.pub"; trust remove "$OLD"; is "alter weg, neuer gilt" $? 0
release 1.6.0; sign 1.6.0; fetch --ref v1.6.0; is "alter Schlüssel gilt nicht mehr" "$?:$(code)" "3:1.5.0"
: > "$W/etc/allowed_signers"; fetch --ref v1.6.0; is "leere Datei: alles abgelehnt" "$?:$(code)" "3:1.5.0"

echo "--- Freigabe mit Passkey"
if command -v go >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
(cd "$ROOT/agent" && HOME="$REAL_HOME" CGO_ENABLED=0 go build -o "$W/hostd" ./cmd/rimperio-hostd) || exit 1
export RIMPERIO_HOSTD_BIN="$W/hostd" RIMPERIO_STATE_DIR="$W/state"
mkdir -p "$W/state/approvals"
pk() { python3 "$HERE/passkey-sim.py" "$@"; }
manifest() { printf 'rimperio-release 1\nproduct rimperio-server\nversion %s\ncommit %s\ntree %s\n' "$1" "$(g rev-parse "$2^{commit}")" "$(g rev-parse "$2^{tree}")"; }
approve() { manifest "$1" "${3:-v$1}" | pk approve "$W/${2:-pk}" > "$W/state/approvals/rimperio-server-$1.json"; }
fp() { "$W/hostd" passkey-list | awk '{print $1}' | sed -n "${1}p"; }
trust off; [ ! -e "$W/etc/allowed_signers" ]; is "Pflicht aus" $? 0
trust passkey Unsinn; is "unlesbarer Code abgelehnt" $? 1
[ -e "$W/etc/passkeys.json" ]; is "nichts hinterlegt" $? 1
trust passkey "$(pk new "$W/pk")"; is "Passkey hinterlegt" $? 0
trust list; is "Liste zeigt ihn" "$(grep -c ' passkey ' "$W/out")" 1
sign 1.6.0; fetch; is "nur angehängte Unterschrift reicht nicht" "$?:$(code)" "3:1.5.0"
pk new "$W/pk2" >/dev/null; approve 1.6.0 pk2; fetch --ref v1.6.0; is "fremder Passkey abgelehnt" "$?:$(code)" "3:1.5.0"
approve 1.6.0 pk v1.5.0; fetch --ref v1.6.0; is "Freigabe für einen anderen Commit abgelehnt" "$?:$(code)" "3:1.5.0"
approve 1.6.0; RIMPERIO_HOSTD_BIN=/gibt/es/nicht fetch --ref v1.6.0; is "ohne Host-Helfer abgelehnt" "$?:$(code)" "3:1.5.0"
fetch --ref v1.6.0; is "freigegeben: wird geholt" "$?:$(code)" "0:1.6.0"
is "Manifest abgelegt" "$(sed -n 's/^version //p' "$W/etc/manifests/1.6.0.txt")" 1.6.0
release 1.7.0; approve 1.7.0; commit 1.7.0 "böse"; g tag -f v1.7.0 >/dev/null
fetch --ref v1.7.0; is "nach der Freigabe verschobenes Tag abgelehnt" "$?:$(code)" "3:1.6.0"
release 1.8.0; release 1.9.0; approve 1.8.0; fetch; is "nimmt 1.8.0, übergeht 1.9.0" "$?:$(code)" "0:1.8.0"
approve 1.7.0; fetch --ref v1.7.0; is "freigegeben, aber älter: abgelehnt" "$?:$(code)" "3:1.8.0"
trust remove "$(fp 1)"; is "letzter Passkey bleibt" $? 1
trust add "$W/key.pub"; trust remove "$(fp 1)"; is "mit Schlüssel daneben entfernbar" $? 0
approve 1.9.0; fetch --ref v1.9.0; is "entfernter Passkey gilt nicht mehr" "$?:$(code)" "3:1.8.0"
sign 1.9.0; fetch --ref v1.9.0; is "Unterschrift gilt weiter" "$?:$(code)" "0:1.9.0"
trust passkey "$(pk new "$W/pk")"; trust remove "$(ssh-keygen -lf "$W/key.pub" | awk '{print $2}')"; is "Schlüssel weg, Passkey bleibt" $? 0
[ -e "$W/etc/allowed_signers" ]; is "kein Schlüssel mehr" $? 1
release 2.0.0; sign 2.0.0; fetch; is "Pflicht gilt weiter" "$?:$(code)" "3:1.9.0"
elif [ -n "${CI:-}" ]; then echo "Go oder python3 fehlt"; exit 1
else echo "ausgelassen (Go oder python3 fehlt)"; fi

echo; echo "$PASSED ok, $FAILED Fehler"; [ "$FAILED" -eq 0 ]
