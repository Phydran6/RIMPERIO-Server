#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Datei:        install-agent.sh
# Projekt:      RIMPERIO — Agent
# Autor:        Phydran6
# Version:      2026.12.29.12.00.00
#
# Beschreibung: Richtet den RIMPERIO-Agent (Fernwartung) auf Linux ein — nicht
#               als root, sondern unter einem eigenen Dienstkonto:
#
#                 * Dienstkonto: Standard "rimperio", wählbar mit --user. Fehlt
#                   es, wird es angelegt (Systemkonto, ohne Anmeldung, ohne
#                   Passwort). root ist ausgeschlossen.
#                 * Alles unter /opt/RMM/rimperio:
#                     bin/rimperio-agent    Programm                 root,  0755
#                     lib/rimperio-helper   Hilfsskript (für sudo)   root,  0755
#                     etc/agent.json        Konfiguration mit Token  Konto, 0600
#                     var/                  Arbeitsverzeichnis       Konto, 0700
#                   Außerhalb liegt nur, was systemd und sudo verlangen:
#                     /etc/systemd/system/rimperio-agent.service
#                     /etc/sudoers.d/rimperio-agent
#                 * Rechte (--sudo): "limited" (Standard) erlaubt dem Konto per
#                   sudo genau das Hilfsskript: Paketlisten auffrischen, die
#                   freigegebenen Updates einspielen, Neustart, Deinstallation
#                   und das Agent-Update (geprüfter Download der neuen Version
#                   aus dem Release, Austausch, Dienst-Neustart). Dazu nur
#                   lesend: RAID-Zustand der Hardware-Controller
#                   (storage-report) und Hardware-Angaben (hw-report).
#                   Ab 0.55 auch die SSH-Härtung (ssh-harden: nur Schlüssel,
#                   root aus, SSH-CA aus OpenBao; mit Probe und Rückfall, auf
#                   dem RIMPERIO-Server selbst abgelehnt), ab 0.74 der
#                   QEMU-Gastagent auf Proxmox-VMs (guest-agent). Das Agent-Update
#                   erneuert das Hilfsskript aus dem geprüften neuen Programm.
#                   Das Skript prüft jede Angabe selbst. "full" erlaubt
#                   zusätzlich sudo für Befehle aus der Oberfläche, "none" gar
#                   nichts (dann keine Updates und kein Neustart aus der Ferne).
#                 * Docker: Gibt es die Gruppe docker, bekommt der Dienst sie
#                   dazu (für Container-Updates). --no-docker lässt das weg.
#                 * Logs: Der Agent liest das Journal (Gruppe systemd-journal
#                   bzw. adm) und schickt die Logs selbst an den Server — ein
#                   Agent für alles. Ein früherer Log-Agent (rimperio-log-agent)
#                   wird abgelöst, seine Leseposition übernommen.
#                   --keep-log-agent lässt ihn stehen.
#
#               Das Skript selbst braucht root (sudo) — nur, um Konto, Dienst
#               und Verzeichnisse anzulegen. Ein zweiter Lauf aktualisiert:
#               Programm, Hilfsskript und Dienst werden ersetzt, die Anmeldung
#               bleibt (dann geht es auch ohne --secret). Ältere Installationen
#               (root, /usr/local/bin, /etc/rimperio) werden dabei übernommen.
#
#               Nach dem Start wartet das Skript auf den ersten Check-in. Hat
#               der Server für den Rechner noch eine Deinstallation eingereiht
#               (bisherige Anmeldung), führt der Agent sie dabei aus — das
#               Skript sagt dann genau das, statt "startet nicht". Das Skript
#               arbeitet in / : Ein gelöschtes Arbeitsverzeichnis (z. B. nach
#               einer Deinstallation aus /opt/RMM/rimperio heraus) stört nicht.
#
# Aufruf:
#   curl -sSL https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/agent/installer/linux/install-agent.sh \
#     | sudo bash -s -- --server https://rmm.example.de --secret SCHLÜSSEL [--site Buero] [--user rimperio]
#
#   Weitere Optionen:  --desc TEXT  --insecure  --sudo limited|full|none
#                      --no-docker  --keep-log-agent  --binary DATEI (statt Download)
#   Entfernen:         … | sudo bash -s -- uninstall [--keep-record]
#   Per Umgebung:      SERVER, SECRET, SITE, DESC, INSECURE=1, RIMPERIO_USER,
#                      RIMPERIO_SUDO, RIMPERIO_DOCKER=0, RIMPERIO_BINARY,
#                      RIMPERIO_BASE_URL (Download-Quelle)
# ---------------------------------------------------------------------------
set -euo pipefail
umask 022

# Stand die Shell in einem gelöschten Ordner (etwa /opt/RMM/rimperio nach einer
# Deinstallation), meldet sonst jeder Unterbefehl "getcwd". Relative Pfade
# (--binary) werden vorher gegen den alten Ort aufgelöst.
START_DIR="$(pwd -P 2>/dev/null || true)"
cd /

BASE="/opt/RMM/rimperio"
SERVICE="rimperio-agent"
UNIT="/etc/systemd/system/${SERVICE}.service"
LOG_UNIT="/etc/systemd/system/rimperio-log-agent.service"
SUDOERS="/etc/sudoers.d/rimperio-agent"
BIN="${BASE}/bin/rimperio-agent"
HELPER="${BASE}/lib/rimperio-helper"
CONF="${BASE}/etc/agent.json"
LEGACY_BIN="/usr/local/bin/rimperio-agent"
LEGACY_CONF_DIR="/etc/rimperio"
# Ab dieser Version kennt der Agent /opt/RMM/rimperio und das Dienstkonto.
MIN_VERSION="2026.11.08.17.00.00"
# Steht im Kommentarfeld eines Kontos, das ein RIMPERIO-Installer angelegt hat.
# Nur solche Konten entfernt die Deinstallation wieder.
ACCOUNT_MARK="RIMPERIO Agent"

ACTION="install"
SERVER="${SERVER:-}"
SECRET="${SECRET:-}"
SITE="${SITE:-Standard}"
DESC="${DESC:-}"
INSECURE="${INSECURE:-0}"
AGENT_USER="${RIMPERIO_USER:-}"
SUDO_MODE="${RIMPERIO_SUDO:-limited}"
DOCKER="${RIMPERIO_DOCKER:-1}"
LOCAL_BINARY="${RIMPERIO_BINARY:-}"
KEEP_RECORD=0
KEEP_LOG_AGENT="${RIMPERIO_KEEP_LOG_AGENT:-0}"
BASE_URL="${RIMPERIO_BASE_URL:-https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download}"

AGENT_GROUP=""
AGENT_VERSION=""
REUSE_CONF=""
RUNS_AS=""
DOCKER_NOTE="nein"
LOGS_NOTE="nein (keine Gruppe systemd-journal/adm)"

say()  { printf '%s\n' "$*"; }
warn() { printf 'Hinweis: %s\n' "$*" >&2; }
die()  { printf 'Fehler: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
RIMPERIO-Agent (Fernwartung) für Linux einrichten — läuft als eigenes Dienstkonto, nicht als root.

  sudo bash install-agent.sh --server URL --secret SCHLÜSSEL [Optionen]
  sudo bash install-agent.sh uninstall [--keep-record]

  --server URL       Adresse des RIMPERIO-Servers, z. B. https://rmm.example.de
  --secret S         Zugangsschlüssel aus der Oberfläche (am besten eine Einladung).
                     Bei einem zweiten Lauf nicht nötig: die Anmeldung bleibt.
  --site NAME        Standort/Gruppe (Standard: Standard)
  --desc TEXT        Beschreibung des Rechners
  --insecure         TLS-Prüfung aus (nur Labor mit Selbstzertifikat)
  --user NAME        Dienstkonto (Standard: rimperio; wird angelegt, wenn es fehlt)
  --sudo MODUS       limited (Standard): Updates, Neustart, Deinstallation über das
                     Hilfsskript · full: zusätzlich sudo für Befehle aus der
                     Oberfläche · none: keine Rechte
  --no-docker        dem Dienst die Gruppe docker nicht geben
  --keep-log-agent   einen vorhandenen Log-Agent (rimperio-log-agent) nicht ablösen
  --binary DATEI     dieses Programm statt des Downloads (offline, Tests)
  --keep-record      (uninstall) Eintrag auf dem Server behalten

Alles liegt unter /opt/RMM/rimperio.
EOF
}

need_value() { [ $# -ge 2 ] && [ -n "$2" ] || die "$1 braucht einen Wert."; }

while [ $# -gt 0 ]; do
    case "$1" in
        install)       ACTION="install"; shift ;;
        uninstall)     ACTION="uninstall"; shift ;;
        --server)      need_value "$@"; SERVER="$2"; shift 2 ;;
        --secret)      need_value "$@"; SECRET="$2"; shift 2 ;;
        --site)        need_value "$@"; SITE="$2"; shift 2 ;;
        --desc)        need_value "$@"; DESC="$2"; shift 2 ;;
        --insecure)    INSECURE=1; shift ;;
        --user)        need_value "$@"; AGENT_USER="$2"; shift 2 ;;
        --sudo)        need_value "$@"; SUDO_MODE="$2"; shift 2 ;;
        --no-docker)   DOCKER=0; shift ;;
        --keep-log-agent) KEEP_LOG_AGENT=1; shift ;;
        --binary)      need_value "$@"; LOCAL_BINARY="$2"; shift 2 ;;
        --keep-record) KEEP_RECORD=1; shift ;;
        -h|--help)     usage; exit 0 ;;
        *)             die "Unbekannte Option: $1 (--help zeigt alle)" ;;
    esac
done
if [ -n "$LOCAL_BINARY" ] && [[ "$LOCAL_BINARY" != /* ]]; then
    [ -n "$START_DIR" ] || die "--binary $LOCAL_BINARY: das aktuelle Verzeichnis gibt es nicht mehr — bitte den vollen Pfad angeben."
    LOCAL_BINARY="$START_DIR/$LOCAL_BINARY"
fi

# ===========================================================================
# Prüfen
# ===========================================================================

require_root() {
    [ "$(id -u)" -eq 0 ] \
        || die "Bitte mit sudo ausführen. Nur die Einrichtung braucht root — der Agent läuft danach unter einem eigenen Konto."
}

require_systemd() {
    if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
        die "systemd fehlt oder läuft nicht — der Agent braucht systemd als Dienstverwaltung."
    fi
    command -v runuser >/dev/null 2>&1 || die "runuser fehlt (util-linux) — bitte nachinstallieren."
}

# Konto, unter dem ein Dienst laut Unit-Datei läuft (leer = root/unbekannt).
unit_user() {
    if [ -f "$1" ]; then
        sed -n 's/^User=//p' "$1" | head -n1
    fi
}

# Ein Konto für alle RIMPERIO-Dienste auf dem Rechner: Fernwartungs- und
# Log-Agent teilen sich /opt/RMM/rimperio.
choose_account() {
    local other
    other="$(unit_user "$LOG_UNIT")"
    if [ "$other" = root ]; then other=""; fi
    if [ -z "$AGENT_USER" ]; then
        AGENT_USER="${other:-rimperio}"
    elif [ -n "$other" ] && [ "$other" != "$AGENT_USER" ]; then
        die "Der Log-Agent auf diesem Rechner läuft als \"$other\". Beide teilen sich $BASE — bitte dasselbe Konto nehmen: --user $other"
    fi
    if [ "$AGENT_USER" = root ]; then
        die "Der Agent läuft absichtlich nicht als root. Bitte ein eigenes Konto nennen (Standard: --user rimperio)."
    fi
    [[ "$AGENT_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] \
        || die "Ungültiger Kontoname \"$AGENT_USER\" — erlaubt: Kleinbuchstaben, Ziffern, _ und -, höchstens 32 Zeichen."
    case "$SUDO_MODE" in
        limited|full|none) ;;
        *) die "--sudo kennt limited, full oder none (nicht \"$SUDO_MODE\")." ;;
    esac
}

# ===========================================================================
# Dienstkonto und Verzeichnisse
# ===========================================================================

ensure_account() {
    if id -u "$AGENT_USER" >/dev/null 2>&1; then
        [ "$(id -u "$AGENT_USER")" -ne 0 ] || die "Das Konto \"$AGENT_USER\" hat die UID 0 und ist damit root."
        say "Dienstkonto \"$AGENT_USER\" ist vorhanden und wird benutzt."
    else
        local shell
        shell="$(command -v nologin 2>/dev/null || echo /bin/false)"
        if getent group "$AGENT_USER" >/dev/null 2>&1; then
            useradd -r -g "$AGENT_USER" -d "$BASE/var" -M -s "$shell" -c "$ACCOUNT_MARK" "$AGENT_USER" \
                || die "Das Dienstkonto \"$AGENT_USER\" ließ sich nicht anlegen (useradd)."
        else
            useradd -r -U -d "$BASE/var" -M -s "$shell" -c "$ACCOUNT_MARK" "$AGENT_USER" \
                || die "Das Dienstkonto \"$AGENT_USER\" ließ sich nicht anlegen (useradd)."
        fi
        say "Dienstkonto \"$AGENT_USER\" angelegt (Systemkonto, ohne Anmeldung und ohne Passwort)."
    fi
    AGENT_GROUP="$(id -gn "$AGENT_USER")"
    # Raspberry Pi: vcgencmd (Temperatur, Drosselung) braucht die Gruppe video.
    if [ -e /dev/vchiq ] && getent group video >/dev/null 2>&1 && ! id -nG "$AGENT_USER" | grep -qw video; then
        usermod -aG video "$AGENT_USER" 2>/dev/null && say "Raspberry Pi erkannt: \"$AGENT_USER\" in die Gruppe video (für vcgencmd)." || true
    fi
}

# Wer in einen der Ordner über dem Hilfsskript schreiben darf, könnte es
# austauschen — und bekäme über die sudo-Regel root. Darum: nur root.
check_root_only() {
    local d="$1" owner mode
    owner="$(stat -c %u "$d")"
    mode="$(stat -c %a "$d")"
    if [ "$owner" != 0 ] || (( (8#$mode & 8#022) != 0 )); then
        die "$d gehört nicht root oder ist für andere beschreibbar (Rechte $mode). So ließe sich das Hilfsskript austauschen. Bitte zuerst richten: chown root:root $d && chmod go-w $d"
    fi
}

# Vor allem anderen (auch vor dem Anlegen des Kontos): Taugt der Ort?
check_layout() {
    [ -d /opt ] || install -d -m 0755 -o root -g root /opt
    check_root_only /opt
    local d
    for d in /opt/RMM "$BASE" "$BASE/bin" "$BASE/lib" "$BASE/etc" "$BASE/var"; do
        if [ -L "$d" ]; then die "$d ist ein symbolischer Link — so nicht. Bitte entfernen und neu starten."; fi
    done
}

prepare_dirs() {
    local d owner mode
    for d in /opt/RMM "$BASE" "$BASE/bin" "$BASE/lib"; do
        if [ -d "$d" ]; then
            owner="$(stat -c %u "$d")"; mode="$(stat -c %a "$d")"
            if [ "$owner" != 0 ] || (( (8#$mode & 8#022) != 0 )); then
                warn "$d gehörte nicht root bzw. war für andere beschreibbar (Rechte $mode) — jetzt root, 0755."
            fi
        fi
        install -d "$d"
        chown root:root "$d"
        chmod 0755 "$d"
    done
    # Nur die Ordner selbst - nie rekursiv: Was darin liegt, gehört dem Konto,
    # und root fasst es nicht an (ein Symlink darin führte sonst sonstwohin).
    for d in "$BASE/etc" "$BASE/var"; do
        install -d "$d"
        chown "$AGENT_USER:$AGENT_GROUP" "$d"
        chmod 0700 "$d"
    done
    strip_acls "$BASE" "$BASE/bin" "$BASE/lib" "$BASE/etc" "$BASE/var"
}

# Trägt /opt (oder /opt/RMM) Standard-ACLs, erben neue Ordner sie, und umask
# gilt dann nicht mehr - eine neue Datei wäre womöglich für alle lesbar. Unsere
# Ordner bekommen deshalb keine geerbten ACLs (nicht rekursiv, s. o.).
strip_acls() {
    command -v setfacl >/dev/null 2>&1 || return 0
    local d
    for d in "$@"; do setfacl -b -k "$d" 2>/dev/null || true; done
}

# Wechselt das Konto (zweiter Lauf mit anderem --user), gehört die Anmeldung
# noch dem bisherigen. Sie wird als dieses Konto gelesen - bevor prepare_dirs
# etc/ dem neuen gibt - und später als das neue geschrieben.
CARRY=""
trap 'if [ -n "$CARRY" ]; then rm -f "$CARRY"; fi' EXIT
carry_old_conf() {
    [ -f "$CONF" ] || return 0
    local owner
    owner="$(stat -c %U "$CONF" 2>/dev/null || true)"
    case "$owner" in ""|root|UNKNOWN|"$AGENT_USER") return 0 ;; esac
    CARRY="$(mktemp)"
    if runuser -u "$owner" -- cat "$CONF" > "$CARRY" 2>/dev/null; then
        say "Die Anmeldung von Konto \"$owner\" geht auf \"$AGENT_USER\" über."
    else
        rm -f "$CARRY"
        CARRY=""
    fi
}

# In etc/ und var/ schreibt nur das Dienstkonto selbst: root schriebe einem
# untergeschobenen Symlink hinterher. Inhalt kommt von stdin. chmod 600
# zusätzlich zu umask: unter Standard-ACLs gälte umask nicht.
write_as_account() {
    runuser -u "$AGENT_USER" -- sh -c 'umask 077; cat > "$1.new" && chmod 600 "$1.new" && mv -f "$1.new" "$1"' sh "$1"
}

# ===========================================================================
# Programm und Hilfsskript
# ===========================================================================

# Versionen: ab 0.0.1 Semantic Versioning (MAJOR.MINOR.PATCH[-vorab]), davor
# Zeitstempel JJJJ.MM.TT.hh.mm.ss. Jede SemVer-Version ist neuer als jeder
# Zeitstempel (wie server/backend/app/versioning.py).
is_semver() { [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$ && ! "$1" =~ ^(19|20|21)[0-9]{2}\. ]]; }
is_stamp()  { [[ "${1//./}" =~ ^[0-9]{14}$ ]]; }

version_ge() { # $1 >= $2
    if is_semver "$1" && is_semver "$2"; then
        local a="${1%%[-+]*}" b="${2%%[-+]*}"
        [ "$(printf '%s\n%s\n' "$a" "$b" | sort -V | tail -n1)" = "$a" ]
    elif is_semver "$1" && is_stamp "$2"; then
        return 0
    elif is_stamp "$1" && is_stamp "$2"; then
        [ "${1//./}" -ge "${2//./}" ]
    else
        return 1
    fi
}

# Prueft die heruntergeladene Datei gegen <url>.sha256 aus dem Release -
# BEVOR sie als root zum ersten Mal laeuft. Nennt der Aufrufer die Pruefsumme
# (RIMPERIO_SHA256, z. B. RIMPERIO aus dem unterschriebenen Release), zaehlt
# nur sie. Fehlt sie oder passt sie nicht, bricht die Installation ab; fuer
# aeltere Releases oder einen eigenen Spiegel: RIMPERIO_ALLOW_UNVERIFIED=1.
verify_download() {
    local file="$1" url="$2" sumfile="$1.sha256" expected actual
    rm -f "$sumfile"
    if [ -n "${RIMPERIO_SHA256:-}" ]; then
        # Eine je Architektur, durch Leerzeichen getrennt - eine davon muss passen.
        [[ "$RIMPERIO_SHA256" =~ ^[0-9a-f]{64}(\ [0-9a-f]{64})*$ ]] || die "RIMPERIO_SHA256 ist unlesbar."
        actual="$(sha256sum "$file" 2>/dev/null | awk '{print $1}')"
        expected="${RIMPERIO_SHA256%% *}"
        if [ -n "$actual" ] && [[ " $RIMPERIO_SHA256 " == *" $actual "* ]]; then expected="$actual"; fi
        printf '%s\n' "$expected" > "$sumfile"
    elif command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 -o "$sumfile" "${url}.sha256" 2>/dev/null || rm -f "$sumfile"
    else
        wget -qO "$sumfile" "${url}.sha256" 2>/dev/null || rm -f "$sumfile"
    fi
    if [ ! -s "$sumfile" ]; then
        rm -f "$sumfile"
        if [ "${RIMPERIO_ALLOW_UNVERIFIED:-}" = 1 ]; then
            say "Hinweis: Zu ${url##*/} gibt es keine Prüfsumme – Download nicht gegengeprüft."
            return 0
        fi
        rm -f "$file"
        die "Zu ${url##*/} gibt es keine Prüfsumme – Installation abgebrochen (trotzdem: RIMPERIO_ALLOW_UNVERIFIED=1)."
    fi
    expected="$(awk 'NR==1 {print tolower($1)}' "$sumfile")"
    rm -f "$sumfile"
    if ! [[ "$expected" =~ ^[0-9a-f]{64}$ ]]; then
        rm -f "$file"
        die "Die Prüfsumme zu ${url##*/} ist unlesbar – Installation abgebrochen."
    fi
    if command -v sha256sum >/dev/null 2>&1; then
        actual="$(sha256sum "$file" | awk '{print $1}')"
    elif command -v shasum >/dev/null 2>&1; then
        actual="$(shasum -a 256 "$file" | awk '{print $1}')"
    else
        rm -f "$file"
        die "Kein sha256sum vorhanden – der Download lässt sich nicht prüfen."
    fi
    if [ "$actual" != "$expected" ]; then
        rm -f "$file"
        die "Prüfsumme stimmt nicht (erwartet $expected, erhalten $actual) – Download beschädigt oder verändert. Installation abgebrochen."
    fi
    say "Prüfsumme stimmt (${expected:0:12}…)."
}

install_binary() {
    local new="$BASE/bin/.rimperio-agent.new" arch url
    rm -f "$new"
    if [ -n "$LOCAL_BINARY" ]; then
        [ -f "$LOCAL_BINARY" ] || die "--binary: $LOCAL_BINARY gibt es nicht."
        cp "$LOCAL_BINARY" "$new"
    else
        case "$(uname -m)" in
            x86_64|amd64)  arch="amd64" ;;
            aarch64|arm64) arch="arm64" ;;
            # Raspberry Pi mit 32-Bit-System: Pi 2/3/4 (armv7), Pi 1 und Zero (armv6)
            armv7l|armv7*|armv8l) arch="armv7" ;;
            armv6l|armv6*) arch="armv6" ;;
            *) die "Nicht unterstützte Architektur: $(uname -m)" ;;
        esac
        url="${BASE_URL}/rimperio-agent-linux-${arch}"
        say "Lade den Agent von ${url} …"
        if command -v curl >/dev/null 2>&1; then
            curl -fsSL --retry 3 -o "$new" "$url" || die "Download fehlgeschlagen: $url"
        elif command -v wget >/dev/null 2>&1; then
            wget -qO "$new" "$url" || die "Download fehlgeschlagen: $url"
        else
            die "Weder curl noch wget vorhanden."
        fi
        verify_download "$new" "$url"
    fi
    chown root:root "$new"
    chmod 0755 "$new"
    AGENT_VERSION="$("$new" version 2>/dev/null | awk '{print $2}' || true)"
    if [ -z "$AGENT_VERSION" ]; then
        rm -f "$new"
        die "Das Programm lässt sich nicht starten (falsche Architektur oder beschädigter Download?)."
    fi
    if ! version_ge "$AGENT_VERSION" "$MIN_VERSION"; then
        rm -f "$new"
        die "Der Agent $AGENT_VERSION ist älter als $MIN_VERSION und kennt das eigene Dienstkonto noch nicht. Wird das Release gerade gebaut: in ein paar Minuten erneut versuchen."
    fi
    # mv statt cp: ein laufender Agent behält seine alte Datei, bis er neu startet.
    mv -f "$new" "$BIN"
    say "Agent $AGENT_VERSION liegt unter $BIN."
}

# Das Hilfsskript ist die einzige Stelle, an der der Agent root bekommt. Es
# nimmt nur feste Aufgaben an und prüft jede Angabe selbst.
write_helper() {
    local tmp="$HELPER.new"
    {
        printf '#!/bin/bash\n'
        printf '# RIMPERIO-Agent — Hilfsskript für Aufgaben, die root brauchen.\n'
        printf '# Angelegt von install-agent.sh (Agent %s). Nicht von Hand ändern —\n' "$AGENT_VERSION"
        printf '# der nächste Lauf des Installers schreibt es neu.\n'
        printf 'AGENT_USER=%q\n' "$AGENT_USER"
        printf 'HELPER_VERSION=%q\n' "$AGENT_VERSION"
        printf 'RELEASE_BASE=%q\n' "$BASE_URL"
        cat <<'HELPER'
#
# Aufgaben (die sudo-Regel in /etc/sudoers.d/rimperio-agent erlaubt nur dieses Skript):
#   pkg-refresh             Paketlisten auffrischen (apt-get update / dnf makecache)
#   pkg-upgrade [PAKET …]   genannte Pakete aktualisieren, ohne Angabe alle
#   pihole-check            Pi-hole nach neuen Versionen sehen lassen
#   pihole-update           Pi-hole aktualisieren (pihole -up)
#   reboot [MINUTEN]        Neustart planen (Standard: in 1 Minute)
#   uninstall               Agent vollständig entfernen
#   agent-update VERSION [SHA256]
#                           Agent auf VERSION (z. B. 0.17.0) bringen: Programm aus dem
#                           Release laden, gegen die Prüfsumme prüfen, austauschen,
#                           Dienst neu starten (vom Server angestoßen)
#   backup-tar [--exclude=MUSTER …] PFAD …
#                           Ordner als tar.gz auf die Standardausgabe (für Backup-
#                           Aufträge; nur absolute, vorhandene Pfade, kein ..)
#   storage-report          RAID-Zustand der Hardware-Controller (storcli, perccli,
#                           MegaCli, omreport, ssacli, arcconf) und zpool status -
#                           nur lesend, feste Aufrufe, keine Angaben
#   hw-report               Hardware-Angaben, die root brauchen: dmidecode (BIOS,
#                           System, Mainboard, CPU, RAM-Module) und SMART aller
#                           Platten außer am USB (smartctl -a -j) - nur lesend,
#                           keine Angaben
#   ssh-harden status|apply strict|keys [--ca BASE64] [--confirm]|confirm|revert
#                           SSH härten: nur Schlüssel, root gar nicht (strict)
#                           oder nur mit Schlüssel (keys), optional die SSH-CA
#                           aus OpenBao; mit Probe und Rückfall (10 Minuten,
#                           bis der Server bestätigt)
#   family lock SITZUNG | end SITZUNG | kill PID KONTO | say KONTO TITEL TEXT
#                           Kindersicherung: Bildschirm sperren, Sitzung beenden,
#                           Programm beenden, Hinweis zeigen - nur für Konten von
#                           Personen (UID ab 1000), nie für das Dienstkonto
#   guest-agent [--linked]  QEMU-Gastagent (genau das Paket qemu-guest-agent)
#                           installieren - nur in einer QEMU/KVM-VM; ohne
#                           --linked nur, wenn der Kanal zu Proxmox da ist
#   version
# Paketnamen werden geprüft: nur Buchstaben, Ziffern und . _ : + ~ -, keine
# Pfade, keine Paketdateien. Aus der Umgebung des Aufrufers zählt nichts.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
umask 022
cd /

BASE=/opt/RMM/rimperio
SERVICE=rimperio-agent
UNIT=/etc/systemd/system/rimperio-agent.service
LOG_UNIT=/etc/systemd/system/rimperio-log-agent.service
SUDOERS=/etc/sudoers.d/rimperio-agent
ACCOUNT_MARK="RIMPERIO Agent"
PKG_RE='^[A-Za-z0-9][A-Za-z0-9._:+~-]{0,200}$'

die() { echo "rimperio-helper: $*" >&2; exit 2; }

[ "$(id -u)" -eq 0 ] || die "muss als root laufen (sudo)"

pkg_manager() {
    if command -v apt-get >/dev/null 2>&1; then echo apt
    elif command -v dnf >/dev/null 2>&1; then echo dnf
    elif command -v yum >/dev/null 2>&1; then echo yum
    else die "kein unterstützter Paketmanager (apt, dnf, yum)"
    fi
}

check_packages() {
    local p
    for p in "$@"; do
        [[ "$p" =~ $PKG_RE ]] || die "kein gültiger Paketname: $p"
        case "$p" in
            *.deb|*.udeb|*.ddeb|*.rpm|*.dsc|*.changes) die "nur Paketnamen, keine Paketdateien: $p" ;;
        esac
    done
}

cmd_pkg_refresh() {
    [ $# -eq 0 ] || die "pkg-refresh erwartet keine Angaben"
    local pm
    pm="$(pkg_manager)"
    case "$pm" in
        apt) DEBIAN_FRONTEND=noninteractive apt-get update -qq ;;
        dnf) dnf -q -y makecache ;;
        yum) yum -q -y makecache ;;
    esac
}

cmd_pkg_upgrade() {
    check_packages "$@"
    local pm
    pm="$(pkg_manager)"
    case "$pm" in
        apt)
            export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
            if [ $# -eq 0 ]; then
                apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade
            else
                # --only-upgrade: nur schon installierte Pakete, nichts Neues.
                apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
                    install --only-upgrade "$@"
            fi ;;
        dnf) dnf -y upgrade "$@" ;;
        yum) yum -y upgrade "$@" ;;
    esac
}

# Pi-hole bringt seine Aktualisierung selbst mit. Aufgerufen wird nur das fest
# installierte Programm, und nur, wenn allein root es ändern kann.
PIHOLE=/usr/local/bin/pihole

run_pihole() {   # <Sekunden> <Angabe>
    local perm
    [ -f "$PIHOLE" ] || die "Pi-hole ist nicht installiert ($PIHOLE)"
    perm="$(stat -L -c '%u %A' "$PIHOLE")"
    [[ "$perm" =~ ^0\ .{5}-..-.$ ]] || die "$PIHOLE gehört nicht root oder ist für andere schreibbar"
    # git und der Installer von Pi-hole erwarten HOME und TERM.
    HOME=/root TERM=dumb DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l timeout "$1" "$PIHOLE" "$2" </dev/null
}

cmd_pihole_check() {
    [ $# -eq 0 ] || die "pihole-check erwartet keine Angaben"
    run_pihole 150 updatechecker
}

cmd_pihole_update() {
    [ $# -eq 0 ] || die "pihole-update erwartet keine Angaben"
    run_pihole 3300 -up
}

# QEMU-Gastagent für Proxmox VE: IP-Adressen, sauberes Herunterfahren,
# Dateisysteme anhalten bei Snapshots. Der Rechner prüft selbst, ob das passt;
# --linked heißt: RIMPERIO kennt die VM in Proxmox, dann auch ohne Kanal
# (VM-Option noch aus). Ein vorhandener Gastagent bleibt, wie er ist.
QGA_PORT=/dev/virtio-ports/org.qemu.guest_agent.0

qga_done() {   # <Ergebnis>
    if [ -e "$QGA_PORT" ]; then echo "@@channel=yes"; else echo "@@channel=no"; fi
    if systemctl is-active --quiet qemu-guest-agent 2>/dev/null; then echo "@@active=yes"; else echo "@@active=no"; fi
    echo "@@result=$1"
}

cmd_guest_agent() {
    local linked=0 virt pm
    case "$#:${1:-}" in
        0:) ;;
        1:--linked) linked=1 ;;
        *) die "guest-agent erwartet nichts oder --linked" ;;
    esac
    # Container melden sich hier als lxc, docker …, echte Hardware als none.
    virt="$(systemd-detect-virt 2>/dev/null || true)"
    case "$virt" in
        kvm|qemu) ;;
        *) qga_done not_vm; return 0 ;;
    esac
    if command -v qemu-ga >/dev/null 2>&1; then qga_done present; return 0; fi
    if [ "$linked" = 0 ] && [ ! -e "$QGA_PORT" ]; then qga_done no_channel; return 0; fi
    pm="$(pkg_manager)"
    case "$pm" in
        apt)
            # needrestart nur auflisten lassen: keine fremden Dienste neu starten.
            export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
            apt-get -o DPkg::Lock::Timeout=300 update -qq || echo "Paketlisten nicht aufgefrischt - weiter mit den vorhandenen."
            apt-get -y -o DPkg::Lock::Timeout=300 -o Dpkg::Options::=--force-confdef \
                -o Dpkg::Options::=--force-confold install --no-install-recommends qemu-guest-agent ;;
        dnf|yum) "$pm" -y install qemu-guest-agent ;;
    esac
    command -v qemu-ga >/dev/null 2>&1 || die "qemu-guest-agent ist nach der Installation nicht da"
    # Je nach Distribution startet ihn udev, sobald der Kanal da ist ("static").
    systemctl enable qemu-guest-agent >/dev/null 2>&1 || true
    if [ -e "$QGA_PORT" ]; then
        systemctl start qemu-guest-agent || echo "Der Dienst qemu-guest-agent startet nicht."
    fi
    qga_done installed
}

cmd_reboot() {
    [ $# -le 1 ] || die "reboot erwartet höchstens eine Angabe (Minuten)"
    local minutes="${1:-1}"
    [[ "$minutes" =~ ^[0-9]{1,5}$ ]] || die "Minuten bitte als Zahl"
    minutes=$((10#$minutes))
    [ "$minutes" -ge 1 ] || minutes=1
    shutdown -r "+$minutes" "RIMPERIO: Neustart nach Updates" 2>&1 || systemctl reboot
}

# Agent-Update: Programm der genannten Version aus dem Release, Prüfsumme ist
# Pflicht, die Datei muss sich mit genau dieser Version melden. Ausgetauscht
# wird per mv (der laufende Agent behält seine Datei bis zum Neustart), neu
# gestartet über eine eigene, kurzlebige Unit - der Neustart beendet sonst
# auch diesen Aufruf.
# Hilfsskript aus dem neuen (geprüften) Programm erneuern (ab 0.55). Ältere
# Programme kennen "helper-script" nicht - dann bleibt das bisherige. Das neue
# muss sich als Bash-Skript lesen lassen und die eigenen Kopfwerte tragen.
refresh_helper() {
    local bin="$1" ver="$2" self tmp
    self="$(readlink -f "$0")"
    [ "$self" = "$BASE/lib/rimperio-helper" ] || return 0
    tmp="$BASE/lib/.rimperio-helper.new"
    rm -f "$tmp"
    if ! "$bin" helper-script -user "$AGENT_USER" -release "$RELEASE_BASE" > "$tmp" 2>/dev/null ||
       ! grep -qx "HELPER_VERSION='$ver'" "$tmp" || ! bash -n "$tmp" 2>/dev/null; then
        rm -f "$tmp"
        echo "Hilfsskript bleibt (das Programm $ver bringt keins mit)."
        return 0
    fi
    chown root:root "$tmp"
    chmod 0755 "$tmp"
    mv -f "$tmp" "$self"
    echo "Hilfsskript erneuert ($ver)."
}

cmd_agent_update() {
    [ $# -eq 1 ] || [ $# -eq 2 ] || die "agent-update erwartet die Version (z. B. 0.17.0) und auf Wunsch die Prüfsumme"
    local pin="${2:-}"
    [ -z "$pin" ] || [[ "$pin" =~ ^[0-9a-f]{64}$ ]] || die "keine gültige Prüfsumme: $pin"
    local ver="${1#v}" arch base url new="$BASE/bin/.rimperio-agent.new" expected actual got
    [[ "$ver" =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$ ]] || die "keine gültige Version: $1"
    case "$(uname -m)" in
        x86_64|amd64)  arch="amd64" ;;
        aarch64|arm64) arch="arm64" ;;
        armv7l|armv7*|armv8l) arch="armv7" ;;
        armv6l|armv6*) arch="armv6" ;;
        *) die "Architektur $(uname -m) wird nicht unterstützt" ;;
    esac
    base="${RELEASE_BASE:-https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download}"
    case "$base" in
        */releases/latest/download) base="${base%/releases/latest/download}/releases/download/v${ver}" ;;
        # Mit festem Release installiert (unterschriebener Installationsbefehl)
        */releases/download/v*) base="${base%/*}/v${ver}" ;;
    esac
    url="${base%/}/rimperio-agent-linux-${arch}"
    rm -f "$new" "$new.sha256"
    echo "Lade Agent $ver: $url"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 -o "$new" "$url" || die "Download fehlgeschlagen: $url"
        curl -fsSL --retry 3 -o "$new.sha256" "$url.sha256" || { rm -f "$new"; die "keine Prüfsumme zu $url – Update abgebrochen"; }
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$new" "$url" || die "Download fehlgeschlagen: $url"
        wget -qO "$new.sha256" "$url.sha256" || { rm -f "$new"; die "keine Prüfsumme zu $url – Update abgebrochen"; }
    else
        die "weder curl noch wget vorhanden"
    fi
    expected="$(awk '{print tolower($1); exit}' "$new.sha256")"
    rm -f "$new.sha256"
    # Prüfsumme aus dem unterschriebenen Release (nennt der Server): Sie zählt,
    # nicht die Datei, die neben dem Programm auf GitHub liegt.
    if [ -n "$pin" ]; then expected="$pin"; fi
    actual="$(sha256sum "$new" | awk '{print $1}')"
    if [[ ! "$expected" =~ ^[0-9a-f]{64}$ ]] || [ "$expected" != "$actual" ]; then
        rm -f "$new"
        die "Prüfsumme stimmt nicht (erwartet ${expected:-?}, erhalten $actual) – Update abgebrochen"
    fi
    chown root:root "$new"
    chmod 0755 "$new"
    got="$("$new" version 2>/dev/null | awk '{print $2}' || true)"
    if [ "$got" != "$ver" ]; then
        rm -f "$new"
        die "die geladene Datei meldet Version \"${got:-?}\" statt $ver – Update abgebrochen"
    fi
    mv -f "$new" "$BASE/bin/rimperio-agent"
    echo "Agent $ver liegt unter $BASE/bin/rimperio-agent (Prüfsumme ok)."
    refresh_helper "$BASE/bin/rimperio-agent" "$ver"
    if command -v systemd-run >/dev/null 2>&1 &&
       systemd-run --unit="${SERVICE}-restart-$$" --description="RIMPERIO-Agent neu starten" \
           --on-active=3 /bin/systemctl restart "$SERVICE" >/dev/null 2>&1; then
        echo "@@RESTART=Der Dienst startet in wenigen Sekunden mit $ver neu."
    else
        echo "@@RESTART=Der Dienst startet jetzt mit $ver neu."
        systemctl restart --no-block "$SERVICE"
    fi
}

# Läuft dieser Aufruf im Dienst des Agents selbst (Auftrag vom Server)?
in_agent_service() { grep -qs "/${SERVICE}\.service" /proc/self/cgroup; }

unit_user() {
    if [ -f "$1" ]; then sed -n 's/^User=//p' "$1" | head -n1; fi
}

# Wohnt der Log-Agent ebenfalls unter /opt/RMM/rimperio? Dann bleibt das Verzeichnis.
log_agent_here() { [ -f "$LOG_UNIT" ] && grep -q "$BASE/" "$LOG_UNIT"; }

remove_account() {
    local entry
    entry="$(getent passwd "$AGENT_USER" || true)"
    [ -n "$entry" ] || return 0
    if [ "$(printf '%s' "$entry" | cut -d: -f5)" != "$ACCOUNT_MARK" ]; then
        echo "Konto \"$AGENT_USER\" bleibt — es war schon vor RIMPERIO da."
        return 0
    fi
    if [ "$(unit_user "$LOG_UNIT")" = "$AGENT_USER" ]; then
        echo "Konto \"$AGENT_USER\" bleibt — der Log-Agent läuft noch darunter."
        return 0
    fi
    pkill -KILL -u "$AGENT_USER" 2>/dev/null || true
    sleep 1
    if userdel "$AGENT_USER" 2>/dev/null; then
        echo "Dienstkonto \"$AGENT_USER\" entfernt."
    else
        echo "Dienstkonto \"$AGENT_USER\" ließ sich nicht entfernen — bitte selbst: userdel $AGENT_USER"
    fi
}

cmd_uninstall() {
    [ $# -eq 0 ] || die "uninstall erwartet keine Angaben"
    if in_agent_service; then
        # Auftrag vom Server: Das Stoppen des Dienstes beendete auch dieses
        # Skript. Darum als eigene, kurzlebige Unit weiter.
        if command -v systemd-run >/dev/null 2>&1 &&
           systemd-run --unit="${SERVICE}-remove-$$" --description="RIMPERIO-Agent entfernen" \
               /bin/bash "$0" uninstall >/dev/null 2>&1; then
            echo "Deinstallation läuft — der Dienst wird gleich beendet."
            return 0
        fi
        # Ohne systemd-run: erst alles entfernen, den Dienst zuletzt anhalten.
        systemctl disable "$SERVICE" >/dev/null 2>&1 || true
        rm -f "$UNIT" "$SUDOERS" "$BASE/bin/rimperio-agent" "$BASE/etc/agent.json"
        if ! log_agent_here; then rm -rf "$BASE"; rmdir /opt/RMM 2>/dev/null || true; fi
        systemctl daemon-reload 2>/dev/null || true
        echo "Agent entfernt. Das Dienstkonto \"$AGENT_USER\" bleibt — bitte selbst: userdel $AGENT_USER"
        systemctl stop --no-block "$SERVICE" 2>/dev/null || true
        return 0
    fi

    echo "Entferne den RIMPERIO-Agent …"
    if [ -f "$UNIT" ]; then
        timeout 45 systemctl stop "$SERVICE" 2>/dev/null || systemctl kill -s KILL "$SERVICE" 2>/dev/null || true
        systemctl disable "$SERVICE" >/dev/null 2>&1 || true
        rm -f "$UNIT"
        systemctl daemon-reload 2>/dev/null || true
        systemctl reset-failed "$SERVICE" 2>/dev/null || true
        echo "Dienst $SERVICE entfernt."
    fi
    rm -f "$SUDOERS"
    rm -f "$BASE/bin/rimperio-agent" "$BASE/bin/.rimperio-agent.new" "$BASE/etc/agent.json"
    remove_account
    if log_agent_here; then
        rm -f "$0"
        echo "Der Log-Agent bleibt eingerichtet — $BASE bleibt bestehen."
    else
        rm -rf "$BASE"
        rmdir /opt/RMM 2>/dev/null || true
        echo "$BASE entfernt."
    fi
    echo "RIMPERIO-Agent entfernt."
}

cmd_backup_tar() {
    # "--check": nur melden, dass es die Aufgabe gibt (der Server fragt vorher).
    if [ "${1:-}" = "--check" ]; then echo "backup-tar ok"; return 0; fi
    local args=() paths=() p
    for p in "$@"; do
        case "$p" in
            --exclude=*)
                [[ "$p" != *$'\n'* ]] || die "ungültiges Muster"
                args+=("$p") ;;
            -*) die "unbekannte Angabe: $p" ;;
            *)
                [[ "$p" == /* ]] || die "nur absolute Pfade: $p"
                [[ "$p" != *$'\n'* && "/$p/" != */../* ]] || die "ungültiger Pfad: $p"
                [ -e "$p" ] || die "gibt es nicht: $p"
                paths+=("$p") ;;
        esac
    done
    [ ${#paths[@]} -gt 0 ] || die "backup-tar erwartet mindestens einen Pfad"
    command -v tar >/dev/null 2>&1 || die "tar fehlt"
    # Nur lesen, nichts schreiben: Ausgabe geht auf stdout an den Agent.
    tar -czf - --ignore-failed-read --warning=no-file-changed ${args[@]+"${args[@]}"} -- "${paths[@]}"
}

# Werkzeug suchen: absolute Pfade direkt, sonst im PATH.
find_tool() {
    local c
    for c in "$@"; do
        if [[ "$c" == /* ]]; then
            [ -x "$c" ] && { echo "$c"; return 0; }
        else
            command -v "$c" 2>/dev/null && return 0
        fi
    done
    return 1
}

# Nur lesen: RAID-Zustand für den Agent (raid_linux.go). Abschnitte mit
# "@@SECTION name", Aufrufe fest verdrahtet.
cmd_storage_report() {
    [ $# -eq 0 ] || die "storage-report erwartet keine Angaben"
    local t n i
    if t="$(find_tool storcli64 storcli /opt/MegaRAID/storcli/storcli64 /opt/MegaRAID/storcli/storcli)"; then
        echo "@@SECTION storcli"; timeout 90 "$t" /call show J 2>/dev/null || true
    fi
    if t="$(find_tool perccli64 perccli /opt/MegaRAID/perccli/perccli64 /opt/MegaRAID/perccli/perccli)"; then
        echo "@@SECTION perccli"; timeout 90 "$t" /call show J 2>/dev/null || true
    fi
    if t="$(find_tool MegaCli64 megacli MegaCli /opt/MegaRAID/MegaCli/MegaCli64 /opt/MegaRAID/MegaCli/MegaCli)"; then
        echo "@@SECTION megacli"; timeout 90 "$t" -LDInfo -Lall -aALL -NoLog 2>/dev/null || true
    fi
    if t="$(find_tool omreport /opt/dell/srvadmin/bin/omreport)"; then
        echo "@@SECTION omreport"; timeout 90 "$t" storage vdisk 2>/dev/null || true
    fi
    if t="$(find_tool ssacli hpssacli hpacucli /opt/smartstorageadmin/ssacli/bin/ssacli)"; then
        echo "@@SECTION ssacli"; timeout 90 "$t" ctrl all show config 2>/dev/null || true
    fi
    if t="$(find_tool arcconf /usr/Arcconf/arcconf /usr/sbin/arcconf)"; then
        echo "@@SECTION arcconf"
        n="$(timeout 60 "$t" LIST 2>/dev/null | sed -n 's/.*Controllers found: *\([0-9]*\).*/\1/p' | head -n1)"
        for ((i=1; i<=${n:-0} && i<=8; i++)); do
            echo "@@CONTROLLER $i"; timeout 90 "$t" GETCONFIG "$i" LD 2>/dev/null || true
        done
    fi
    if command -v zpool >/dev/null 2>&1; then
        echo "@@SECTION zpool"; timeout 60 zpool status 2>/dev/null || true
    fi
}

# Nur lesen: Hardware-Angaben für die Inventur (DMI, SMART).
cmd_hw_report() {
    [ $# -eq 0 ] || die "hw-report erwartet keine Angaben"
    local dev typ rest count=0
    if command -v dmidecode >/dev/null 2>&1; then
        echo "@@SECTION dmidecode"; timeout 60 dmidecode -t 0,1,2,3,4,16,17 2>/dev/null || true
    fi
    if command -v smartctl >/dev/null 2>&1; then
        while read -r dev _ typ rest; do
            [[ "$dev" =~ ^/dev/[A-Za-z0-9/_-]{1,64}$ ]] || continue
            [[ "$typ" =~ ^[a-z0-9,+_-]{1,32}$ ]] || typ=auto
            count=$((count + 1)); [ "$count" -le 64 ] || break
            # USB-Adapter hängen sich an smartctl teils auf: auslassen.
            if [[ "$(readlink -f "/sys/class/block/${dev##*/}" 2>/dev/null)" == */usb* ]]; then
                echo "@@SECTION usb-skip $dev"; continue
            fi
            echo "@@SECTION smart $dev $typ"
            timeout 60 smartctl -a -j -d "$typ" "$dev" 2>/dev/null || true
        done < <(timeout 60 smartctl --scan 2>/dev/null)
    fi
}

# ---------------------------------------------------------------------------
# SSH-Härtung (vom Server angestoßen, ab 0.55). Nur eigene Dateien:
#   /etc/ssh/sshd_config.d/09-rimperio-agent.conf   Einstellungen
#   /etc/ssh/rimperio_agent_ca.pub                  CA aus OpenBao (optional)
# apply prüft vorher (sshd -t, wirkt die Datei?), lädt sshd neu und fragt ihn
# danach, welche Anmeldungen er anbietet. Klappt etwas nicht, kommt sofort der
# alte Stand zurück. Sonst bleibt ein Rückfall in 10 Minuten stehen, den erst
# "confirm" abräumt - der Server schickt das, sobald das Ergebnis bei ihm ist.
# Die Sicherung liegt nur für root (nie im Ordner des Agent-Kontos).
SSH_DROPIN=/etc/ssh/sshd_config.d/09-rimperio-agent.conf
SSH_CA=/etc/ssh/rimperio_agent_ca.pub
SSH_STATE=/var/lib/rimperio-helper/ssh
SSH_TIMER=rimperio-ssh-rollback

sshd_bin() { command -v sshd 2>/dev/null || { [ -x /usr/sbin/sshd ] && echo /usr/sbin/sshd; }; }

# Wirksame Einstellung (sshd -T, Kleinbuchstaben); erste Zeile.
# awk liest bis zum Ende (kein exit): sonst bräche SIGPIPE mit pipefail ab.
sshd_value() { { "$(sshd_bin)" -T 2>/dev/null || true; } | awk -v k="$1" '$1 == k && !d { $1 = ""; sub(/^ /, ""); print; d = 1 }'; }

# sshd -t; Fehler auf stderr. Mit ssh.socket (Ubuntu ab 22.10) gibt es
# /run/sshd erst mit der ersten Verbindung - dann legen wir es an, wie es
# ssh.service selbst täte (RuntimeDirectory), und prüfen noch einmal.
sshd_test() {
    local out
    out="$("$(sshd_bin)" -t 2>&1)" && return 0
    if printf '%s' "$out" | grep -q 'privilege separation directory: /run/sshd'; then
        install -d -m 0755 -o root -g root /run/sshd && out="$("$(sshd_bin)" -t 2>&1)" && return 0
    fi
    printf '%s\n' "$out" >&2
    return 1
}

sshd_reload() {
    if systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null; then return 0; fi
    # Socket-Aktivierung (Ubuntu ab 22.10): jede Verbindung liest neu.
    if systemctl is-active --quiet ssh.socket 2>/dev/null; then return 0; fi
    pkill -HUP -o -x sshd 2>/dev/null
}

# Konten mit Anmeldung (UID >= 1000, Shell) und Schlüssel in authorized_keys.
ssh_key_accounts() {
    local user uid home shell f
    while IFS=: read -r user _ uid _ _ home shell; do
        [ "$uid" -ge 1000 ] 2>/dev/null && [ "$uid" -ne 65534 ] || continue
        case "$shell" in */nologin|*/false|"") continue ;; esac
        for f in "$home/.ssh/authorized_keys" "$home/.ssh/authorized_keys2"; do
            if [ -f "$f" ] && grep -Eq '^[^#]*(ssh-|ecdsa-|sk-)' "$f" 2>/dev/null; then echo "$user"; break; fi
        done
    done < <(getent passwd)
}

root_has_keys() {
    local f
    for f in /root/.ssh/authorized_keys /root/.ssh/authorized_keys2; do
        [ -f "$f" ] && grep -Eq '^[^#]*(ssh-|ecdsa-|sk-)' "$f" 2>/dev/null && return 0
    done
    return 1
}

# Fragt sshd, welche Anmeldungen er anbietet (ohne sich anzumelden).
ssh_offered() {
    local port addr out
    port="$(sshd_value port)"; port="${port:-22}"
    addr="$(sshd_value listenaddress | awk 'NR == 1 {print $1}')"
    case "$addr" in ""|0.0.0.0:*|"[::]":*) addr=127.0.0.1 ;; *) addr="${addr%:*}"; addr="${addr#[}"; addr="${addr%]}" ;; esac
    command -v ssh >/dev/null 2>&1 || { echo "?"; return 0; }
    out="$(timeout 15 ssh -o BatchMode=yes -o PreferredAuthentications=none -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null -o ConnectTimeout=8 -o LogLevel=ERROR -p "$port" \
        rimperio-probe@"$addr" true 2>&1 || true)"
    printf '%s\n' "$out" | sed -n 's/.*Permission denied (\(.*\)).*/\1/p' | awk 'NR == 1'
}

ssh_status() {
    local f
    echo "@@sshd=$([ -n "$(sshd_bin)" ] && echo yes || echo no)"
    [ -n "$(sshd_bin)" ] || return 0
    echo "@@rimperio_server=$([ -e /etc/ssh/sshd_config.d/10-rimperio.conf ] && echo yes || echo no)"
    echo "@@include=$(grep -Eqi '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config\.d/' /etc/ssh/sshd_config 2>/dev/null && echo yes || echo no)"
    f=none
    [ -f "$SSH_DROPIN" ] && f="$(sed -n 's/^# RIMPERIO-Stufe: //p' "$SSH_DROPIN" | awk 'NR == 1')"
    echo "@@hardened=${f:-unknown}"
    echo "@@ca=$([ -f "$SSH_CA" ] && awk '{print $1" "$2; exit}' "$SSH_CA" || echo none)"
    echo "@@password_authentication=$(sshd_value passwordauthentication)"
    echo "@@kbd_interactive=$(sshd_value kbdinteractiveauthentication)"
    echo "@@permit_root_login=$(sshd_value permitrootlogin)"
    echo "@@trusted_user_ca_keys=$(sshd_value trustedusercakeys)"
    echo "@@key_accounts=$(ssh_key_accounts | paste -sd, -)"
    echo "@@root_keys=$(root_has_keys && echo yes || echo no)"
    echo "@@rollback_pending=$(systemctl is-active --quiet "$SSH_TIMER.timer" 2>/dev/null && echo yes || echo no)"
}

# Alten Stand zurück (Sicherung von apply). Ohne Sicherung: eigene Dateien weg.
ssh_restore() {
    if [ -d "$SSH_STATE" ]; then
        if [ -f "$SSH_STATE/dropin" ]; then cp -p "$SSH_STATE/dropin" "$SSH_DROPIN"; else rm -f "$SSH_DROPIN"; fi
        if [ -f "$SSH_STATE/ca" ]; then cp -p "$SSH_STATE/ca" "$SSH_CA"; else rm -f "$SSH_CA"; fi
    fi
    sshd_reload || true
}

ssh_disarm() {
    systemctl stop "$SSH_TIMER.timer" "$SSH_TIMER.service" 2>/dev/null || true
    systemctl reset-failed "$SSH_TIMER.timer" "$SSH_TIMER.service" 2>/dev/null || true
    rm -rf "$SSH_STATE"
}

cmd_ssh_harden() {
    local sub="${1:-}" level="" ca="" confirm=0 accounts methods root_now current
    shift || true
    case "$sub" in
        status) [ $# -eq 0 ] || die "ssh-harden status erwartet keine Angaben"; ssh_status; return 0 ;;
        confirm)
            [ $# -eq 0 ] || die "ssh-harden confirm erwartet keine Angaben"
            # Frist schon abgelaufen (Zeitgeber hat zurückgenommen)? Dann ehrlich melden.
            if [ -d "$SSH_STATE" ]; then ssh_disarm; echo "@@result=confirmed"; else echo "@@result=expired"; fi
            ssh_status; return 0 ;;
        rollback)
            # Vom Zeitgeber: keine Bestätigung vom Server gekommen.
            [ $# -eq 0 ] || die "ssh-harden rollback erwartet keine Angaben"
            [ -d "$SSH_STATE" ] || { echo "nichts zurückzunehmen"; return 0; }
            # Nicht ssh_disarm: das stoppte diese Unit (uns selbst) mittendrin.
            ssh_restore; rm -rf "$SSH_STATE"
            logger -t rimperio-helper -p authpriv.warning -- "SSH-Härtung ohne Bestätigung zurückgenommen" 2>/dev/null || true
            echo "@@result=rolled_back"; return 0 ;;
        revert)
            [ $# -eq 0 ] || die "ssh-harden revert erwartet keine Angaben"
            ssh_disarm
            rm -f "$SSH_DROPIN" "$SSH_CA"
            sshd_test || die "sshd -t meldet Fehler (siehe oben)"
            sshd_reload || die "sshd ließ sich nicht neu laden"
            echo "@@result=reverted"; ssh_status; return 0 ;;
        apply) ;;
        *) die "ssh-harden: status | apply strict|keys [--ca BASE64] [--confirm] | confirm | revert" ;;
    esac
    level="${1:-}"; shift || true
    case "$level" in strict|keys) ;; *) die "ssh-harden apply: Stufe strict oder keys" ;; esac
    while [ $# -gt 0 ]; do
        case "$1" in
            --ca)
                [ $# -ge 2 ] || die "--ca erwartet den Schlüssel (Base64)"
                [[ "$2" =~ ^[A-Za-z0-9+/=]{20,2000}$ ]] || die "--ca: kein Base64"
                ca="$( { printf '%s' "$2" | base64 -d 2>/dev/null || true; } | awk 'NR == 1 {print $1" "$2}')"
                [[ "$ca" =~ ^ssh-ed25519\ AAAA[A-Za-z0-9+/=]{20,200}$ ]] || die "--ca: kein ssh-ed25519-Schlüssel"
                shift 2 ;;
            --confirm) confirm=1; shift ;;
            *) die "ssh-harden apply: unbekannte Angabe $1" ;;
        esac
    done
    [ -n "$(sshd_bin)" ] || die "kein sshd auf diesem Rechner"
    [ ! -e /etc/ssh/sshd_config.d/10-rimperio.conf ] || \
        die "Das ist der RIMPERIO-Server selbst - dort härtet der Host-Helfer (Einstellungen → Terminal)."
    grep -Eqi '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config\.d/' /etc/ssh/sshd_config 2>/dev/null || \
        die "sshd_config bindet sshd_config.d nicht ein (Include fehlt) - bitte selbst ergänzen."
    if [ -n "$ca" ]; then
        current="$(sshd_value trustedusercakeys)"
        case "$current" in ""|none|"$SSH_CA") ;; *) die "TrustedUserCAKeys ist schon gesetzt ($current) - RIMPERIO ändert das nicht." ;; esac
    fi
    # Bleibt danach ein Weg hinein? Konten mit Schlüssel (bei "keys" auch root).
    accounts="$(ssh_key_accounts | paste -sd, -)"
    if [ -z "$accounts" ] && { [ "$level" = strict ] || ! root_has_keys; } && [ "$confirm" -ne 1 ]; then
        echo "@@need_confirm=Kein Konto hat einen SSH-Schlüssel - nach der Härtung ginge SSH nur noch per Zertifikat oder gar nicht."
        exit 3
    fi

    # Sicherung (nur root) und Rückfall in 10 Minuten, bevor sich etwas ändert.
    ssh_disarm
    install -d -m 0700 -o root -g root "$SSH_STATE"
    [ -f "$SSH_DROPIN" ] && cp -p "$SSH_DROPIN" "$SSH_STATE/dropin"
    [ -f "$SSH_CA" ] && cp -p "$SSH_CA" "$SSH_STATE/ca"
    if command -v systemd-run >/dev/null 2>&1; then
        systemd-run --unit="$SSH_TIMER" --collect --timer-property=AccuracySec=10s --description="RIMPERIO: SSH-Härtung ohne Bestätigung zurücknehmen" \
            --on-active=600 /bin/bash "$0" ssh-harden rollback >/dev/null 2>&1 \
            || echo "Hinweis: kein Rückfall-Zeitgeber (systemd-run) - nur die Probe schützt."
    fi

    {
        echo "# RIMPERIO: SSH-Härtung über den Agent ($(date -u +%Y-%m-%dT%H:%M:%SZ))."
        echo "# RIMPERIO-Stufe: $level"
        echo "# Zurücknehmen in RIMPERIO (Gerät → Sicherheit) oder: Datei löschen, sshd neu laden."
        echo "PasswordAuthentication no"
        echo "KbdInteractiveAuthentication no"
        echo "ChallengeResponseAuthentication no"
        if [ "$level" = strict ]; then echo "PermitRootLogin no"; else echo "PermitRootLogin prohibit-password"; fi
        if [ -n "$ca" ]; then echo "TrustedUserCAKeys $SSH_CA"; fi
    } > "$SSH_DROPIN.new"
    chmod 0644 "$SSH_DROPIN.new"
    if [ -n "$ca" ]; then printf '%s rimperio-openbao-ca\n' "$ca" > "$SSH_CA.new"; chmod 0644 "$SSH_CA.new"; mv -f "$SSH_CA.new" "$SSH_CA"; fi
    mv -f "$SSH_DROPIN.new" "$SSH_DROPIN"
    # Ältere sshd kennen KbdInteractiveAuthentication nicht: dann ohne.
    if ! sshd_test 2>/dev/null; then
        sed -i '/^KbdInteractiveAuthentication/d' "$SSH_DROPIN"
    fi
    if ! sshd_test; then
        ssh_restore; ssh_disarm; die "sshd -t lehnt die Einstellungen ab - nichts geändert"
    fi
    # Wirkt die Datei? (Eine frühere Datei in sshd_config.d gewinnt sonst.)
    # sshd -T nennt prohibit-password je nach Version auch without-password.
    root_now="$(sshd_value permitrootlogin)"
    case "$level:$root_now" in strict:no|keys:without-password|keys:prohibit-password) root_now=ok ;; esac
    if [ "$(sshd_value passwordauthentication)" != no ] || [ "$root_now" != ok ]; then
        ssh_restore; ssh_disarm
        die "Die Einstellungen greifen nicht - eine andere Datei in sshd_config.d oder sshd_config setzt sie vorher. Nichts geändert."
    fi
    if ! sshd_reload; then ssh_restore; ssh_disarm; die "sshd ließ sich nicht neu laden - alter Stand zurück"; fi
    sleep 1
    # Probe: sshd antwortet und bietet nur noch Schlüssel an.
    methods="$(ssh_offered)"
    if [ "$methods" != "?" ]; then
        if [ -z "$methods" ] || [[ ",$methods," != *publickey* ]] || [[ ",$methods," == *password* ]] ||
           [[ ",$methods," == *keyboard-interactive* ]]; then
            ssh_restore; ssh_disarm
            die "Probe fehlgeschlagen (sshd bietet: ${methods:-keine Antwort}) - alter Stand zurück"
        fi
    fi
    echo "@@result=applied"
    echo "@@offered=$methods"
    ssh_status
}

# --- Kindersicherung (Agent: internal/family) ---
family_uid() {
    local uid
    [[ "$1" =~ ^[A-Za-z0-9_][A-Za-z0-9_.@-]{0,99}$ ]] || die "kein gültiges Konto"
    uid="$(id -u -- "$1" 2>/dev/null)" || die "Konto $1 gibt es nicht"
    { [ "$uid" -ge 1000 ] && [ "$1" != "$AGENT_USER" ]; } || die "Konto $1 gehört keiner Person"
    echo "$uid"
}

family_session() {
    local name
    [[ "$1" =~ ^[A-Za-z0-9]{1,20}$ ]] || die "keine gültige Sitzung"
    name="$(loginctl show-session "$1" -p Name --value 2>/dev/null)" || die "Sitzung $1 gibt es nicht"
    family_uid "$name" >/dev/null
}

cmd_family() {
    local uid
    case "${1:-}" in
        lock) [ $# -eq 2 ] || die "family lock SITZUNG"
              family_session "$2"; loginctl lock-session "$2" ;;
        end)  [ $# -eq 2 ] || die "family end SITZUNG"
              family_session "$2"; loginctl terminate-session "$2" ;;
        kill) { [ $# -eq 3 ] && [[ "$2" =~ ^[1-9][0-9]{0,9}$ ]]; } || die "family kill PID KONTO"
              uid="$(family_uid "$3")"
              [ "$(stat -c %u "/proc/$2" 2>/dev/null || echo weg)" = "$uid" ] || return 0
              kill -TERM "$2" 2>/dev/null || true
              for _ in 1 2 3 4 5 6; do
                  [ -d "/proc/$2" ] || return 0
                  sleep 0.5
              done
              [ "$(stat -c %u "/proc/$2" 2>/dev/null || echo weg)" != "$uid" ] || kill -KILL "$2" 2>/dev/null || true ;;
        say)  [ $# -eq 4 ] || die "family say KONTO TITEL TEXT"
              uid="$(family_uid "$2")"
              command -v notify-send >/dev/null 2>&1 && [ -S "/run/user/$uid/bus" ] || return 0
              timeout 5 runuser -u "$2" -- env "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus" \
                  notify-send -u critical -a RIMPERIO -- "${3:0:200}" "${4:0:500}" || true ;;
        *) die "family: lock, end, kill oder say" ;;
    esac
}

# Jede Aufgabe steht im Journal (journalctl -t rimperio-helper) - auch abgelehnte.
# Die regelmäßigen, nur lesenden Abfragen nicht: sie kämen alle paar Minuten.
case "${1:-}" in
    storage-report|hw-report|version) ;;
    ssh-harden) [ "${2:-}" = status ] || logger -t rimperio-helper -p authpriv.notice -- "Aufgabe von ${SUDO_USER:-root}: ssh-harden ${2:-}" 2>/dev/null || true ;;
    family) [ "${2:-}" = say ] || logger -t rimperio-helper -p authpriv.notice -- "Aufgabe von ${SUDO_USER:-root}: $*" 2>/dev/null || true ;;
    *) logger -t rimperio-helper -p authpriv.notice -- "Aufgabe von ${SUDO_USER:-root}: $*" 2>/dev/null || true ;;
esac

case "${1:-}" in
    pkg-refresh) shift; cmd_pkg_refresh "$@" ;;
    pkg-upgrade) shift; cmd_pkg_upgrade "$@" ;;
    pihole-check) shift; cmd_pihole_check "$@" ;;
    pihole-update) shift; cmd_pihole_update "$@" ;;
    reboot)      shift; cmd_reboot "$@" ;;
    uninstall)   shift; cmd_uninstall "$@" ;;
    agent-update) shift; cmd_agent_update "$@" ;;
    backup-tar)  shift; cmd_backup_tar "$@" ;;
    storage-report) shift; cmd_storage_report "$@" ;;
    hw-report)   shift; cmd_hw_report "$@" ;;
    ssh-harden)  shift; cmd_ssh_harden "$@" ;;
    family)      shift; cmd_family "$@" ;;
    guest-agent) shift; cmd_guest_agent "$@" ;;
    version)     echo "rimperio-helper $HELPER_VERSION (Konto $AGENT_USER)" ;;
    *) die "unbekannte Aufgabe \"${1:-}\" — erlaubt: pkg-refresh, pkg-upgrade [PAKET …], pihole-check, pihole-update, reboot [MINUTEN], uninstall, agent-update VERSION [SHA256], backup-tar PFAD …, storage-report, hw-report, ssh-harden, family, guest-agent, version" ;;
esac
HELPER
    } > "$tmp"
    chown root:root "$tmp"
    chmod 0755 "$tmp"
    bash -n "$tmp" || die "Das Hilfsskript ist fehlerhaft — Abbruch."
    mv -f "$tmp" "$HELPER"
}

# ===========================================================================
# Anmeldung
# ===========================================================================

# Wert aus der flachen agent.json des Agents (eine Angabe je Zeile).
json_value() {
    sed -n "s/^[[:space:]]*\"$1\":[[:space:]]*\"\([^\"]*\)\".*/\1/p" "$2" 2>/dev/null | head -n1
}

# Gibt es schon eine Anmeldung bei diesem Server? Dann bleibt sie — eine
# zweite Anmeldung desselben Rechners lehnt der Server ohnehin ab.
find_enrollment() {
    local f url token
    for f in "$CONF" "$LEGACY_CONF_DIR/agent.json"; do
        [ -f "$f" ] || continue
        url="$(json_value server_url "$f")"
        token="$(json_value agent_token "$f")"
        if [ -z "$token" ] || [ -z "$url" ]; then continue; fi
        if [ -z "$SERVER" ] || [ "${url%/}" = "${SERVER%/}" ]; then
            REUSE_CONF="$f"
            SERVER="$url"
            return 0
        fi
        warn "Bisher angemeldet bei $url, jetzt bei $SERVER. Den alten Eintrag dort bitte in der Oberfläche entfernen."
        return 1
    done
    return 1
}

adopt_enrollment() {
    local owner
    if [ "$REUSE_CONF" != "$CONF" ]; then
        # Ältere Installation: /etc/rimperio gehört root - root liest, das Konto schreibt.
        write_as_account "$CONF" < "$REUSE_CONF"
        say "Bestehende Anmeldung übernommen: $REUSE_CONF → $CONF"
    else
        if [ -n "$CARRY" ]; then
            write_as_account "$CONF" < "$CARRY"
            rm -f "$CARRY"
            CARRY=""
        fi
        owner="$(stat -c %U "$CONF")"
        if [ "$owner" != "$AGENT_USER" ]; then
            die "$CONF gehört \"$owner\" statt dem Dienstkonto — bitte die Datei entfernen und mit --secret neu anmelden."
        fi
        say "Die Anmeldung bei $SERVER bleibt bestehen."
    fi
    if [ -n "$SECRET" ]; then say "Der Zugangsschlüssel wird dafür nicht gebraucht."; fi
}

enroll() {
    [ -n "$SERVER" ] || die "Fehlt: --server (Adresse des RIMPERIO-Servers)."
    [ -n "$SECRET" ] || die "Fehlt: --secret (Zugangsschlüssel aus der Oberfläche, am besten eine Einladung)."
    local args=(enroll -server "$SERVER" -secret "$SECRET" -site "$SITE")
    if [ -n "$DESC" ]; then args+=(-desc "$DESC"); fi
    if [ "$INSECURE" = 1 ]; then args+=(-insecure); fi
    rm -f "$CONF"   # entfernt nur den Eintrag, folgt keinem Symlink
    say "Melde den Agent am Server an …"
    # Als Dienstkonto: Die Konfiguration gehört von Anfang an ihm, nicht root.
    (cd "$BASE/var" && runuser -u "$AGENT_USER" -- "$BIN" "${args[@]}") \
        || die "Anmeldung am Server fehlgeschlagen (siehe oben). Aufräumen: sudo $HELPER uninstall"
}

# ===========================================================================
# Rechte (sudo)
# ===========================================================================

ensure_sudo() {
    command -v sudo >/dev/null 2>&1 && return 0
    say "sudo fehlt — wird installiert (für Updates und Neustart aus der Ferne) …"
    if command -v apt-get >/dev/null 2>&1; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo >/dev/null 2>&1 \
            || { apt-get update -qq >/dev/null 2>&1 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo >/dev/null 2>&1; } || true
    elif command -v dnf >/dev/null 2>&1; then
        dnf install -y -q sudo >/dev/null 2>&1 || true
    elif command -v yum >/dev/null 2>&1; then
        yum install -y -q sudo >/dev/null 2>&1 || true
    fi
    command -v sudo >/dev/null 2>&1
}

write_sudoers() {
    if [ "$SUDO_MODE" = none ]; then
        rm -f "$SUDOERS"
        say "Keine sudo-Regel (--sudo none): Updates und Neustart aus der Ferne gehen nicht."
        return 0
    fi
    if ! ensure_sudo; then
        warn "sudo ließ sich nicht installieren — der Agent läuft ohne Rechte für Updates und Neustart."
        SUDO_MODE=none
        rm -f "$SUDOERS"
        return 0
    fi
    local tmp tty_line
    tmp="$(mktemp)"
    # "!requiretty" hilft auf alten RHEL-Ständen (Dienste haben kein Terminal);
    # sudo-rs (Ubuntu ab 25.10) kennt die Option nicht - dann ohne.
    for tty_line in "Defaults:$AGENT_USER !requiretty" ""; do
        {
            echo "# RIMPERIO-Agent: Rechte des Dienstkontos \"$AGENT_USER\" — angelegt von install-agent.sh."
            echo "# Updates, Neustart, Deinstallation und Backups (lesen) gehen nur über das Hilfsskript; es prüft"
            echo "# jede Angabe selbst. Die Datei verschwindet mit dem Agent."
            if [ -n "$tty_line" ]; then echo "$tty_line"; fi
            echo "$AGENT_USER ALL=(root) NOPASSWD: $HELPER"
            if [ "$SUDO_MODE" = full ]; then
                echo "# --sudo full: Befehle aus der Oberfläche dürfen sudo benutzen (wie root)."
                echo "$AGENT_USER ALL=(ALL:ALL) NOPASSWD: ALL"
            fi
        } > "$tmp"
        if visudo -cf "$tmp" >/dev/null 2>&1; then break; fi
        if [ -z "$tty_line" ]; then
            rm -f "$tmp"
            die "Die sudo-Regel wäre ungültig (visudo) — nichts geändert."
        fi
    done
    install -m 0440 -o root -g root "$tmp" "$SUDOERS"
    rm -f "$tmp"
    if ! grep -Eqs '^[[:space:]]*[#@]includedir[[:space:]]+/etc/sudoers\.d' /etc/sudoers; then
        warn "/etc/sudoers bindet /etc/sudoers.d nicht ein — die sudo-Regel greift so nicht."
    fi
}

verify_sudo() {
    [ "$SUDO_MODE" != none ] || return 0
    if runuser -u "$AGENT_USER" -- sudo -n "$HELPER" version >/dev/null 2>&1; then
        say "sudo-Regel greift: Updates und Neustart laufen über $HELPER."
    else
        warn "Das Konto \"$AGENT_USER\" kommt per sudo nicht an das Hilfsskript — Updates aus der Ferne gehen so nicht. Prüfen: sudo -l -U $AGENT_USER"
    fi
}

# ===========================================================================
# Dienst
# ===========================================================================

# Ältere Log-Agents hießen als Dienst ebenfalls rimperio-agent. Nicht
# überschreiben, sondern umbenennen: Er läuft weiter, bis install-linux.sh ihn
# neu einrichtet (dann ebenfalls ohne root).
rescue_old_log_agent() {
    if [ ! -f "$UNIT" ] || ! grep -q 'rimperio_agent.py' "$UNIT"; then
        return 0
    fi
    timeout 30 systemctl stop "$SERVICE" 2>/dev/null || true
    systemctl disable "$SERVICE" >/dev/null 2>&1 || true
    if [ -f "$LOG_UNIT" ]; then
        rm -f "$UNIT"   # der Log-Agent ist schon neu eingerichtet — nur ein Rest
        systemctl daemon-reload
        return 0
    fi
    warn "Unter dem Dienstnamen $SERVICE lief noch der ältere Log-Agent. Er heißt jetzt rimperio-log-agent und läuft weiter. Bitte bei Gelegenheit mit install-linux.sh neu einrichten — dann ebenfalls ohne root."
    sed 's/^Description=.*/Description=RIMPERIO Log-Agent (ältere Fassung)/' "$UNIT" > "$LOG_UNIT"
    rm -f "$UNIT"
    systemctl daemon-reload
    systemctl enable rimperio-log-agent >/dev/null 2>&1 || true
    systemctl start rimperio-log-agent 2>/dev/null \
        || warn "Der ältere Log-Agent ließ sich nicht wieder starten: journalctl -u rimperio-log-agent"
}

# Der frühere Log-Agent (Python, Dienst rimperio-log-agent) wird abgelöst: Der
# Agent liest das Journal jetzt selbst. Seine Leseposition (var/log-agent.cursor)
# bleibt liegen — der Agent macht dort weiter, ohne Lücke und ohne Doppel.
# Konfiguration samt Log-Schlüssel und Programm verschwinden.
take_over_log_agent() {
    local unit name old_dir
    for unit in "$LOG_UNIT" /etc/systemd/system/rimperio-logship.service; do
        [ -f "$unit" ] || continue
        name="$(basename "$unit" .service)"
        if [ "$KEEP_LOG_AGENT" = 1 ]; then
            warn "Der Log-Agent $name bleibt (--keep-log-agent). Solange er läuft, schickt der Agent selbst keine Logs."
            continue
        fi
        # Ältere Fassungen lagen als root unter /opt/rimperio-agent bzw.
        # /opt/rimperio-logship - samt Log-Schlüssel. Mit dem Dienst gehen sie.
        old_dir="$(grep -o '/opt/rimperio-\(agent\|logship\)/' "$unit" 2>/dev/null | head -n1 || true)"
        timeout 30 systemctl stop "$name" 2>/dev/null || true
        systemctl disable "$name" >/dev/null 2>&1 || true
        rm -f "$unit"
        case "$old_dir" in
            /opt/rimperio-agent/|/opt/rimperio-logship/) rm -rf "$old_dir" ;;
        esac
        say "Log-Agent $name abgelöst — der Agent liest das Journal jetzt selbst (Leseposition übernommen)."
    done
    if [ "$KEEP_LOG_AGENT" != 1 ]; then
        rm -f "$BASE/lib/log-agent.py" "$BASE/etc/log-agent.json" "$BASE/etc/log-agent.json.tmp"
    fi
    systemctl daemon-reload 2>/dev/null || true
}

# Gruppe, die das ganze Journal lesen darf.
journal_group() {
    if getent group systemd-journal >/dev/null 2>&1; then echo systemd-journal
    elif getent group adm >/dev/null 2>&1; then echo adm
    fi
}

write_unit() {
    local groups_line="" nnp_line="" groups="" jgroup
    if [ "$DOCKER" != 0 ] && getent group docker >/dev/null 2>&1; then
        groups="docker"
        DOCKER_NOTE="ja (Gruppe docker, für Container-Updates)"
    fi
    jgroup="$(journal_group)"
    if [ -n "$jgroup" ]; then
        groups="${groups:+$groups }$jgroup"
        LOGS_NOTE="ja — Journal über die Gruppe $jgroup (an/aus und Stufe in der Oberfläche)"
    fi
    if [ -n "$groups" ]; then
        groups_line="SupplementaryGroups=$groups"
    fi
    if [ "$SUDO_MODE" = none ]; then
        nnp_line="NoNewPrivileges=true"
    fi
    cat > "$UNIT.new" <<EOF
# RIMPERIO-Agent (Fernwartung) — angelegt von install-agent.sh, Agent ${AGENT_VERSION}.
# Läuft als Dienstkonto "${AGENT_USER}", nicht als root. Rechte für Updates und
# Neustart: /etc/sudoers.d/rimperio-agent (nur das Hilfsskript).
[Unit]
Description=RIMPERIO Agent (Fernwartung)
Documentation=https://github.com/Phydran6/RIMPERIO-Server/tree/main/agent
After=network-online.target
Wants=network-online.target
RequiresMountsFor=${BASE}
ConditionFileIsExecutable=${BIN}

[Service]
Type=simple
User=${AGENT_USER}
Group=${AGENT_GROUP}
${groups_line}
ExecStart=${BIN} run
WorkingDirectory=${BASE}/var
Environment=HOME=${BASE}/var
Restart=always
RestartSec=30
TimeoutStopSec=30
${nnp_line}

[Install]
WantedBy=multi-user.target
EOF
    chmod 0644 "$UNIT.new"
    mv -f "$UNIT.new" "$UNIT"
}

# Hat sich der Agent eben selbst entfernt? Dann lag auf dem Server noch eine
# Deinstallation für die bisherige Anmeldung (Oberfläche: "Agent deinstallieren").
agent_removed_itself() {
    [[ "$1" == *"Deinstallation vom Server angefordert"* ]] || [ ! -e "$BIN" ]
}

start_service() {
    # SELinux (RHEL & Co.): Kennzeichnung der neuen Dateien richten.
    if command -v restorecon >/dev/null 2>&1; then
        restorecon -R "$BASE" "$UNIT" "$SUDOERS" 2>/dev/null || true
    fi
    local since log="" i
    since="$(date '+%Y-%m-%d %H:%M:%S')"
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null 2>&1
    systemctl restart "$SERVICE"
    # Auf den ersten Check-in warten (höchstens 20 s): Erst dann ist klar, dass
    # der Server den Agent annimmt — und ob er gleich eine Deinstallation
    # verlangt. Ältere Agents schreiben die Zeile nicht; dann zählt nur, dass
    # der Dienst läuft.
    for i in $(seq 1 20); do
        sleep 1
        log="$(journalctl -u "$SERVICE" --since "$since" --no-pager -o cat 2>/dev/null || true)"
        if agent_removed_itself "$log" || ! systemctl is-active --quiet "$SERVICE"; then break; fi
        if [[ "$log" == *"Erster Check-in ok"* || "$log" == *"Check-in fehlgeschlagen"* ]]; then break; fi
        if [ "$i" -ge 5 ] && ! version_ge "$AGENT_VERSION" 0.24.2; then break; fi
    done
    if agent_removed_itself "$log"; then
        sleep 2   # das Hilfsskript räumt in einer eigenen Unit auf
        printf '\n' >&2
        die "Der Server hatte für diesen Rechner noch eine Deinstallation eingereiht (bisherige Anmeldung, in der Oberfläche \"Agent deinstallieren\"). Der Agent hat sie beim ersten Check-in ausgeführt und sich wieder entfernt. Einfach noch einmal installieren — mit --secret, dann meldet er sich neu an."
    fi
    if ! systemctl is-active --quiet "$SERVICE"; then
        printf '\n--- journalctl -u %s (seit dem Start) ---\n' "$SERVICE" >&2
        journalctl -u "$SERVICE" --since "$since" --no-pager -n 25 >&2 2>/dev/null || true
        printf -- '---\n' >&2
        die "Der Dienst startet nicht (Meldungen oben). Mehr: sudo journalctl -u $SERVICE -n 50 --no-pager"
    fi
    if [[ "$log" == *"Check-in fehlgeschlagen"* ]]; then
        warn "Der Dienst läuft, aber der Check-in am Server klappt noch nicht: $(printf '%s\n' "$log" | grep -m1 'Check-in fehlgeschlagen' || true)"
    fi
    local pid uid
    pid="$(systemctl show -p MainPID "$SERVICE" 2>/dev/null | cut -d= -f2)"
    uid="$(awk '/^Uid:/{print $2}' "/proc/${pid:-0}/status" 2>/dev/null || true)"
    if [ "$uid" = 0 ]; then
        systemctl stop "$SERVICE" || true
        die "Der Dienst lief als root — das darf nicht sein. Bitte $UNIT prüfen."
    fi
    RUNS_AS="$(id -nu "${uid:-$AGENT_USER}" 2>/dev/null || echo "$AGENT_USER")"
}

cleanup_legacy() {
    if [ -e "$LEGACY_BIN" ]; then
        rm -f "$LEGACY_BIN"
        say "Ältere Programmdatei $LEGACY_BIN entfernt."
    fi
    if [ -d "$LEGACY_CONF_DIR" ]; then
        rm -rf "$LEGACY_CONF_DIR"
        say "Ältere Konfiguration $LEGACY_CONF_DIR entfernt."
    fi
}

summary() {
    local rights
    case "$SUDO_MODE" in
        limited) rights="eingeschränkt — Updates, Neustart und Deinstallation nur über das Hilfsskript" ;;
        full)    rights="volles sudo — Befehle aus der Oberfläche dürfen sudo benutzen" ;;
        *)       rights="keine — keine Updates und kein Neustart aus der Ferne" ;;
    esac
    cat <<EOF

==============================================
 RIMPERIO-Agent eingerichtet
==============================================
 Dienst:         $SERVICE — läuft als "$RUNS_AS", nicht als root
 Server:         $SERVER
 Programm:       $BIN ($AGENT_VERSION)
 Konfiguration:  $CONF
 Rechte (sudo):  $rights
 Docker:         $DOCKER_NOTE
 Logs:           $LOGS_NOTE

   systemctl status $SERVICE
   sudo journalctl -u $SERVICE -f      # ohne sudo nur mit Gruppe systemd-journal/adm
   sudo $BIN status
   sudo $BIN uninstall            # alles weg, auch der Eintrag auf dem Server

EOF
}

# ===========================================================================
# Ablauf
# ===========================================================================

do_install() {
    require_root
    require_systemd
    choose_account
    check_layout
    ensure_account
    carry_old_conf
    prepare_dirs
    install_binary
    write_helper
    rescue_old_log_agent
    take_over_log_agent
    if find_enrollment; then
        adopt_enrollment
    else
        enroll
    fi
    write_sudoers
    write_unit
    start_service
    verify_sudo
    cleanup_legacy
    summary
}

do_uninstall() {
    require_root
    if [ -x "$BIN" ]; then
        if [ "$KEEP_RECORD" = 1 ]; then "$BIN" uninstall -keep-record; else "$BIN" uninstall; fi
    elif [ -x "$HELPER" ]; then
        "$HELPER" uninstall
    elif [ -x "$LEGACY_BIN" ]; then
        if [ "$KEEP_RECORD" = 1 ]; then "$LEGACY_BIN" uninstall -keep-record; else "$LEGACY_BIN" uninstall; fi
    else
        say "Kein RIMPERIO-Agent gefunden — nichts zu tun."
    fi
}

case "$ACTION" in
    uninstall) do_uninstall ;;
    *)         do_install ;;
esac
