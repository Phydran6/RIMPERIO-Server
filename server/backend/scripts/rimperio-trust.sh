#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/backend/scripts/rimperio-trust.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.20.00.00
# Beschreibung: Legt auf dem HOST fest, wessen Unterschrift ein Update braucht.
#
#   sudo bash rimperio-trust.sh add "ssh-ed25519 AAAA… name"   Schlüssel hinterlegen
#   sudo bash rimperio-trust.sh add schluessel.pub             dito aus einer Datei
#   sudo bash rimperio-trust.sh passkey CODE                   Passkey aus der Oberfläche
#                                                              (System > Updates) zulassen
#   sudo bash rimperio-trust.sh list                           zeigen
#   sudo bash rimperio-trust.sh remove SHA256:…                einen entfernen
#   sudo bash rimperio-trust.sh off                            Pflicht abschalten
#
# Mit dem ersten Schlüssel gilt die Pflicht: rimperio-update.sh spielt dann nur
# noch unterschriebene Releases ein. Bewusst nur hier auf der Kommandozeile und
# nicht in der Oberfläche - wer RIMPERIO selbst übernimmt, soll die Pflicht
# nicht abschalten können. Einzelheiten: docs/security/release-signing.md
# ---------------------------------------------------------------------------
set -euo pipefail

TRUST_DIR="${RIMPERIO_TRUST_DIR:-/etc/rimperio-release}"
SIGNERS="$TRUST_DIR/allowed_signers"
SIGN_ID="rimperio-release"
PASSKEYS="$TRUST_DIR/passkeys.json"
HOSTD="${RIMPERIO_HOSTD_BIN:-/usr/local/lib/rimperio/rimperio-hostd}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$(cd "$HERE/../../.." && pwd)"

die() { echo "Fehler: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Bitte als root (sudo)."
need_keygen() { command -v ssh-keygen >/dev/null 2>&1 || die "ssh-keygen fehlt (Paket openssh-client)."; }
need_hostd() { [ -x "$HOSTD" ] || die "Der Host-Helfer fehlt ($HOSTD)."; }
passkeys() { [ ! -f "$PASSKEYS" ] || { need_hostd; "$HOSTD" passkey-list; }; }

fingerprint() { ssh-keygen -lf - <<< "$1" 2>/dev/null | awk '{print $2}'; }

# Die Zeilen ohne Vorspann: "typ schlüssel [kommentar]"
keys() { [ -f "$SIGNERS" ] && sed -n "s/^$SIGN_ID namespaces=\"$SIGN_ID\" //p" "$SIGNERS" || true; }

write() {  # write - liest die Schlüsselzeilen von stdin
    local tmp
    install -d -m 0755 "$TRUST_DIR"
    tmp="$(mktemp "$TRUST_DIR/.signers.XXXXXX")"
    sed "s/^/$SIGN_ID namespaces=\"$SIGN_ID\" /" > "$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "$SIGNERS"
}

case "${1:-list}" in
    passkey)
        [ -n "${2:-}" ] || die "Den Code aus der Oberfläche angeben (System > Updates)."
        need_hostd
        "$HOSTD" passkey-add "$2"
        echo "Bitte mit der Anzeige in RIMPERIO vergleichen. Ab jetzt nimmt dieser Server nur noch Releases an, die du freigegeben hast."
        echo "Als Nächstes in RIMPERIO unter System > Updates den installierten Stand bestätigen."
        ;;
    add)
        need_keygen
        key="${2:-}"
        [ -n "$key" ] || die "Öffentlichen Schlüssel angeben (Text oder Datei .pub)."
        [ ! -f "$key" ] || key="$(cat "$key")"
        case "$key" in *"PRIVATE KEY"*) die "Das ist der GEHEIME Schlüssel. Er gehört nie auf einen Server - hierher nur die .pub-Datei." ;; esac
        [ "$(printf '%s\n' "$key" | grep -c .)" -eq 1 ] || die "Genau eine Zeile erwartet."
        read -r type blob comment <<< "$key"
        case "$type" in
            ssh-ed25519|sk-ssh-ed25519@openssh.com|ecdsa-sha2-nistp256|sk-ecdsa-sha2-nistp256@openssh.com) ;;
            *) die "Schlüsselart \"$type\" wird nicht angenommen (ed25519 oder Sicherheitsschlüssel)." ;;
        esac
        [[ "$blob" =~ ^[A-Za-z0-9+/=]+$ ]] || die "Der Schlüssel ist unlesbar."
        comment="$(printf '%s' "${comment:-}" | tr -cd 'A-Za-z0-9@._ -')"
        print="$(fingerprint "$type $blob")"
        [ -n "$print" ] || die "Der Schlüssel ist unlesbar."
        if keys | grep -qF " $blob"; then echo "Schon hinterlegt: $print"; else
            { keys; printf '%s %s %s\n' "$type" "$blob" "$comment"; } | write
            echo "Hinterlegt: $print"
        fi
        echo "Bitte mit der Anzeige auf deinem Rechner vergleichen. Ab jetzt nimmt dieser Server nur noch unterschriebene Releases an."
        echo
        bash "$HERE/rimperio-update.sh" verify --dir "$INSTALL_DIR" \
            || echo "(Kein Problem: Der heutige Stand bleibt laufen. Die Pflicht gilt ab dem nächsten Update.)"
        ;;
    list)
        [ -f "$SIGNERS" ] || [ -f "$PASSKEYS" ] || { echo "Kein Schlüssel hinterlegt - Updates werden ohne Unterschrift angenommen."; exit 0; }
        passkeys
        [ ! -f "$SIGNERS" ] || need_keygen
        while read -r type blob comment; do echo "$(fingerprint "$type $blob") $type $comment"; done < <(keys)
        ;;
    remove)
        [ -n "${2:-}" ] || die "Fingerabdruck angeben (siehe list)."
        list="$(passkeys)"
        if grep -qF -- "$2 passkey " <<< "$list"; then
            [ "$(grep -c . <<< "$list")" -gt 1 ] || [ -n "$(keys)" ] \
                || die "Das ist der letzte Schlüssel. Zuerst den neuen hinterlegen oder die Pflicht abschalten (off)."
            "$HOSTD" passkey-remove "$2"
            exit 0
        fi
        [ -f "$SIGNERS" ] || die "Diesen Fingerabdruck gibt es hier nicht."
        need_keygen
        rest="$(while read -r type blob comment; do
            [ "$(fingerprint "$type $blob")" = "$2" ] || echo "$type $blob $comment"
        done < <(keys))"
        [ "$rest" != "$(keys)" ] || die "Diesen Fingerabdruck gibt es hier nicht."
        if [ -n "$rest" ]; then printf '%s\n' "$rest" | write
        elif [ -n "$list" ]; then rm -f "$SIGNERS"                 # es bleibt ein Passkey: Pflicht gilt weiter
        else die "Das ist der letzte Schlüssel. Zuerst den neuen hinterlegen (add) oder die Pflicht abschalten (off)."; fi
        echo "Entfernt: $2"
        ;;
    off)
        [ -e "$SIGNERS" ] || [ -e "$PASSKEYS" ] || { echo "Die Pflicht ist schon aus."; exit 0; }
        for f in "$SIGNERS" "$PASSKEYS"; do [ ! -e "$f" ] || mv -f "$f" "$f.aus"; done
        echo "Abgeschaltet. Dieser Server nimmt wieder Updates ohne Unterschrift an."
        ;;
    *) die "Aufruf: rimperio-trust.sh add <schlüssel>|passkey <code>|list|remove <fingerabdruck>|off" ;;
esac
