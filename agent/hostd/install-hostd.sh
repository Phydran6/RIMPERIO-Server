#!/bin/sh
# ---------------------------------------------------------------------------
# Datei:        agent/hostd/install-hostd.sh
# Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
# Autor:        Phydran6
# Version:      2026.12.27.00.23.49
# Beschreibung: Richtet den Host-Helfer auf dem RIMPERIO-Server ein (als root).
#
#   Was danach da ist:
#     Konto        rimperio-ops (System, ohne Anmeldung, ohne Gruppe docker)
#     Programm     /usr/local/lib/rimperio/rimperio-hostd          root 0755
#                  /usr/local/sbin/rimperio-hostd (Verweis, für "sudo rimperio-hostd ...")
#     Einstellung  /etc/rimperio-hostd/hostd.conf                  root:rimperio-ops 0640
#     Token        /etc/rimperio-hostd/token                       root:rimperio-ops 0640
#                  <install>/secrets/hostd_token (für das Backend) root:10020 0640,
#                  bis das Backend mTLS spricht (dann gelöscht)
#                  /etc/rimperio-hostd/tls/ (Zertifikat des Sockets aus
#                  OpenBao, root:rimperio-ops 0640; enforced = Token aus)
#                  (mit userns-remap: Versatz:Versatz+10020, siehe
#                  server/deploy/rimperio-userns.sh)
#     sudo         /etc/sudoers.d/rimperio-hostd - genau EIN Befehl:
#                  rimperio-hostd privileged (der root-Teil, prüft selbst)
#     polkit       Neustart des Servers für rimperio-ops
#     Dienst       rimperio-hostd.service (systemd, gehärtet)
#     Socket       /run/rimperio-hostd/hostd.sock
#     Terminal     SSH-Zertifizierungsstelle /etc/rimperio-hostd/ssh_user_ca (root 0600),
#                  sshd_config.d/10-rimperio.conf (TrustedUserCAKeys,
#                  AuthorizedPrincipalsFile), Konto TERMINAL_USER in hostd.conf
#                  (bleibt erhalten; sonst: rimperio aus dem ISO, das Konto hinter
#                  sudo, oder das einzige persönliche Konto der Gruppe sudo/wheel)
#     OpenBao      BAO_ADDR in hostd.conf (127.0.0.1:OPENBAO_HOST_PORT); Angaben
#                  in /etc/rimperio-hostd/openbao.json, Entsperr-Teile und Token
#                  mit systemd-creds verschlüsselt (openbao.cred an den TPM bzw.
#                  den Host-Schlüssel gebunden, openbao-token.cred), alles root
#                  0600, von rimperio-hostd bao-setup angelegt; bleibt beim
#                  Entfernen in /root erhalten (nur auf diesem Server lesbar)
#     Entsperren   rimperio-openbao-unseal.service: beim Start mit dem TPM
#                  entsperren (bao-unseal --boot); der Dienst darf dafür
#                  /dev/tpmrm0 nutzen
#
#   Aufruf:
#     install-hostd.sh --binary <pfad> --install-dir /opt/rimperio [--terminal-user <konto>]
#     install-hostd.sh --uninstall
#
#   Gerufen von install.sh, vom Wartungsskript (nach jedem Update) und beim
#   Übergang älterer Installationen vom Dienst hostd-bootstrap. Mehrfach
#   aufrufen ist unschädlich: ein vorhandenes Token bleibt, ein gleiches
#   Programm wird nicht neu gestartet.
#
#   Rückgabe: 0 eingerichtet, 3 der Helfer gehört schon zu einer anderen
#   Installation auf diesem Server (zweite Instanz), sonst Fehler.
# ---------------------------------------------------------------------------
set -eu
umask 022

SVC_USER="rimperio-ops"
LIB_DIR="/usr/local/lib/rimperio"
BIN="$LIB_DIR/rimperio-hostd"
CONF_DIR="/etc/rimperio-hostd"
CONF="$CONF_DIR/hostd.conf"
TOKEN="$CONF_DIR/token"
STATE_DIR="/var/lib/rimperio-hostd"
UNIT="/etc/systemd/system/rimperio-hostd.service"
UNSEAL_UNIT="/etc/systemd/system/rimperio-openbao-unseal.service"
SUDOERS="/etc/sudoers.d/rimperio-hostd"
POLKIT_RULE="/etc/polkit-1/rules.d/60-rimperio-hostd.rules"
POLKIT_PKLA="/etc/polkit-1/localauthority/50-local.d/60-rimperio-hostd.pkla"
SOCKET="/run/rimperio-hostd/hostd.sock"
BACKEND_GID=10020           # Konto des Backends im Container (server/backend/entrypoint.sh)

BINARY=""
INSTALL_DIR="/opt/rimperio"
ACTION="install"
TERMINAL_USER="${RIMPERIO_TERMINAL_USER:-}"

say()  { echo "[rimperio-hostd] $*"; }
die()  { echo "[rimperio-hostd] FEHLER: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --binary)      BINARY="${2:-}"; shift ;;
        --install-dir) INSTALL_DIR="${2:-}"; shift ;;
        --uninstall)   ACTION="uninstall" ;;
        --terminal-user) TERMINAL_USER="${2:-}"; shift ;;
        *)             die "Unbekannter Parameter: $1" ;;
    esac
    shift
done

[ "$(id -u)" = 0 ] || die "Bitte als root ausführen."
INSTALL_DIR="${INSTALL_DIR%/}"

uninstall() {
    systemctl disable --now rimperio-hostd.service rimperio-openbao-unseal.service >/dev/null 2>&1 || true
    rm -f "$UNIT" "$UNSEAL_UNIT" "$SUDOERS" "$POLKIT_RULE" "$POLKIT_PKLA" "$BIN" "$BIN.sha256"
    [ -L /usr/local/sbin/rimperio-hostd ] && rm -f /usr/local/sbin/rimperio-hostd
    # Terminal: sshd vertraut der Zertifizierungsstelle nicht mehr. Die
    # Härtung (09-rimperio-hardening.conf) und sudo mit zweitem Faktor bleiben
    # - sie sind Einstellungen des Servers, kein Teil des Helfers.
    rm -rf /etc/ssh/sshd_config.d/10-rimperio.conf /etc/ssh/rimperio_user_ca.pub /etc/ssh/rimperio_principals
    systemctl reload ssh.service >/dev/null 2>&1 || systemctl reload sshd.service >/dev/null 2>&1 || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    # Den Entsperrschluessel von OpenBao NIE mit wegwerfen - ohne ihn sind alle
    # Zugangsdaten im Volume bao_data verloren. Er bleibt neben dem Ordner.
    if [ -f "$CONF_DIR/openbao.json" ]; then
        keep="/root/rimperio-openbao-$(date +%Y%m%d-%H%M%S)"
        install -d -m 0700 -o root -g root "$keep"
        for f in openbao.json openbao.cred openbao-token.cred; do
            [ -f "$CONF_DIR/$f" ] && install -m 0600 -o root -g root "$CONF_DIR/$f" "$keep/$f"
        done
        say "OpenBao-Schlüssel aufgehoben: $keep (root 0600; die .cred-Dateien lassen sich nur auf diesem Server lesen) - gut verwahren oder löschen, wenn das Volume bao_data weg ist."
    fi
    rm -rf "$CONF_DIR" "$STATE_DIR" /run/rimperio-hostd
    if getent passwd "$SVC_USER" >/dev/null 2>&1; then
        userdel "$SVC_USER" >/dev/null 2>&1 || true
    fi
    say "Host-Helfer entfernt."
}

if [ "$ACTION" = uninstall ]; then
    uninstall
    exit 0
fi

[ -d /run/systemd/system ] || die "Kein systemd - der Host-Helfer braucht systemd. Ohne ihn läuft RIMPERIO, nur ohne Update, Neustart und Zusatzdienste aus der Oberfläche."
if [ -z "$BINARY" ] || [ ! -f "$BINARY" ]; then die "--binary fehlt oder die Datei gibt es nicht."; fi
[ -f "$INSTALL_DIR/docker-compose.yml" ] || die "$INSTALL_DIR ist keine RIMPERIO-Installation (docker-compose.yml fehlt)."

# Wert aus der .env der Installation (für Repository, Zweig, Instanz).
env_value() {
    [ -f "$INSTALL_DIR/.env" ] || return 0
    grep -E "^$1=" "$INSTALL_DIR/.env" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d "\"'\r"
}

ensure_sudo() {
    command -v sudo >/dev/null 2>&1 && return 0
    if command -v apt-get >/dev/null 2>&1; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo >/dev/null 2>&1 || true
    elif command -v dnf >/dev/null 2>&1; then
        dnf install -y -q sudo >/dev/null 2>&1 || true
    fi
    command -v sudo >/dev/null 2>&1
}

# --- Eine Installation je Server ------------------------------------------------
# Der Helfer bedient genau eine Installation. Eine zweite Instanz auf demselben
# Server (install.sh --instance) läuft ohne Host-Aktionen weiter - sie bekommt
# den Helfer der ersten nicht.
if [ -f "$CONF" ]; then
    current="$(sed -n 's/^INSTALL_DIR=//p' "$CONF" | head -n1)"
    if [ -n "$current" ] && [ "$current" != "$INSTALL_DIR" ] && [ -f "$current/docker-compose.yml" ]; then
        say "Der Host-Helfer gehört schon zur Installation $current - $INSTALL_DIR bleibt ohne Host-Aktionen."
        exit 3
    fi
fi

# --- Konto -----------------------------------------------------------------
if ! getent passwd "$SVC_USER" >/dev/null 2>&1; then
    nologin="$(command -v nologin || echo /usr/sbin/nologin)"
    useradd --system --user-group --no-create-home --home-dir "$STATE_DIR" \
        --shell "$nologin" --comment "RIMPERIO Host-Helfer" "$SVC_USER" \
        || die "Konto $SVC_USER ließ sich nicht anlegen."
    say "Konto $SVC_USER angelegt."
fi
# Nie in der Gruppe docker: die wäre root auf dem Host.
if id -nG "$SVC_USER" 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
    gpasswd -d "$SVC_USER" docker >/dev/null 2>&1 || true
fi

# --- Programm ---------------------------------------------------------------
install -d -m 0755 -o root -g root "$LIB_DIR"
new_sum="$(sha256sum "$BINARY" | cut -d' ' -f1)"
old_sum="$(cat "$BIN.sha256" 2>/dev/null || true)"
changed="no"
if [ "$new_sum" != "$old_sum" ] || [ ! -x "$BIN" ]; then
    install -m 0755 -o root -g root "$BINARY" "$BIN.new"
    mv -f "$BIN.new" "$BIN"
    echo "$new_sum" > "$BIN.sha256"
    changed="yes"
fi
# Für die Konsole (bao-unseal, bao-recovery, bao-restore ...): im PATH von root.
# Eine echte Datei dort (nicht von uns) bleibt unangetastet.
if [ -d /usr/local/sbin ] && { [ -L /usr/local/sbin/rimperio-hostd ] || [ ! -e /usr/local/sbin/rimperio-hostd ]; }; then
    ln -sfn "$BIN" /usr/local/sbin/rimperio-hostd
fi

# --- Ordner -----------------------------------------------------------------
# Der Arbeitsordner gehört root: dort legt der root-Teil die Skripte ab, die
# er danach als root startet. Das Dienstkonto darf sie nicht austauschen können.
install -d -m 0700 -o root -g root "$STATE_DIR"
install -d -m 0700 -o root -g root "$STATE_DIR/docker"
install -d -m 0750 -o root -g "$SVC_USER" "$CONF_DIR"

# --- Terminal-Konto -----------------------------------------------------------
# Wer im Terminal im Browser angemeldet wird (SSH, root nur über sudo mit
# Passwort). Ein vorhandener Wert bleibt; ändern: rimperio-hostd terminal-user.
human() {  # persönliches Konto (UID >= 1000) mit Anmelde-Shell?
    entry="$(getent passwd "$1" 2>/dev/null)" || return 1
    uid="$(echo "$entry" | cut -d: -f3)"; shell="$(echo "$entry" | cut -d: -f7)"
    [ "$uid" -ge 1000 ] && [ "$uid" != 65534 ] || return 1
    case "$shell" in *nologin|*/false|"") return 1 ;; esac
}
if [ -z "$TERMINAL_USER" ] && [ -f "$CONF" ]; then
    TERMINAL_USER="$(sed -n 's/^TERMINAL_USER=//p' "$CONF" | tail -n1)"
fi
if [ -z "$TERMINAL_USER" ]; then
    if human rimperio && [ -d /etc/rimperio-appliance ]; then
        TERMINAL_USER="rimperio"                       # ISO
    elif [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ] && human "$SUDO_USER"; then
        TERMINAL_USER="$SUDO_USER"
    else
        found=""
        for g in sudo wheel; do
            for u in $(getent group "$g" 2>/dev/null | cut -d: -f4 | tr ',' ' '); do
                human "$u" && found="$found $u"
            done
        done
        # shellcheck disable=SC2086  # bewusst an Leerzeichen trennen
        set -- $found
        [ $# -eq 1 ] && TERMINAL_USER="$1"
    fi
fi
case "$TERMINAL_USER" in root|*[!a-z0-9_.-]*) TERMINAL_USER="" ;; esac

# --- Einstellungen ------------------------------------------------------------
slug="$(env_value RIMPERIO_REPO_SLUG)"; slug="${slug:-Phydran6/RIMPERIO-Server}"
branch="$(env_value RIMPERIO_BRANCH)"; branch="${branch:-main}"
instance="$(env_value RIMPERIO_NAME)"; instance="${instance:-rimperio}"
bao_port="$(env_value OPENBAO_HOST_PORT)"; bao_port="${bao_port:-18200}"
case "$bao_port" in *[!0-9]*|"") bao_port=18200 ;; esac
tmp="$(mktemp)"
cat > "$tmp" <<EOF
# Von install-hostd.sh geschrieben. Der root-Teil liest nur diese Datei -
# nie Werte vom Aufrufer.
INSTALL_DIR=$INSTALL_DIR
REPO=https://github.com/$slug.git
BRANCH=$branch
INSTANCE=$instance
SOCKET=$SOCKET
TOKEN_FILE=$TOKEN
STATE_DIR=$STATE_DIR
BINARY=$BIN
# Wer den Socket nutzen darf: das Backend (UID 10020, server/backend/entrypoint.sh)
# und root (docker compose exec, Notfall-Overlay). Dazu immer das Token. Mit
# userns-remap gilt 10020 auch als Versatz+10020 (hostd liest daemon.json).
ALLOWED_UIDS=0,10020
# Konto für das Terminal im Browser (SSH, sudo mit Passwort). Leer = kein Terminal.
TERMINAL_USER=$TERMINAL_USER
# OpenBao des Stacks (nur Loopback). Entsperrschluessel: $CONF_DIR/openbao.json (root 0600).
BAO_ADDR=http://127.0.0.1:$bao_port
EOF
install -m 0640 -o root -g "$SVC_USER" "$tmp" "$CONF"
rm -f "$tmp"

# --- Token ------------------------------------------------------------------
# Ein gemeinsames Geheimnis mit dem Backend - bis es mTLS spricht (0.54).
# secrets/ ist 0710 root:10020: das Backend (Gruppe 10020) kommt hinein, liest
# aber nur, was ihm ausdrücklich gehört - das Token, nicht secret_key (0600).
# So findet ein laufendes Backend ein neues Token ohne Neustart.
# Mit userns-remap ist root im Container auf dem Host der Versatz und das
# Backend Versatz+10020 - die Besitzer folgen dem.
USERNS_BASE=0
if [ -x "$INSTALL_DIR/server/deploy/rimperio-userns.sh" ]; then
    USERNS_BASE="$("$INSTALL_DIR/server/deploy/rimperio-userns.sh" base 2>/dev/null || echo 0)"
    case "$USERNS_BASE" in ''|*[!0-9]*) USERNS_BASE=0 ;; esac
fi
BACKEND_GID=$((USERNS_BASE + BACKEND_GID))
install -d -m 0710 -o "$USERNS_BASE" -g "$BACKEND_GID" "$INSTALL_DIR/secrets"
value=""
[ -s "$TOKEN" ] && value="$(cat "$TOKEN")"
[ -z "$value" ] && [ -s "$INSTALL_DIR/secrets/hostd_token" ] && value="$(cat "$INSTALL_DIR/secrets/hostd_token")"
if [ "${#value}" -lt 32 ]; then
    value="$(head -c 48 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    say "Neues Token angelegt."
fi
( umask 077; printf '%s\n' "$value" > "$TOKEN.tmp" ) && chown root:"$SVC_USER" "$TOKEN.tmp" && chmod 0640 "$TOKEN.tmp" && mv -f "$TOKEN.tmp" "$TOKEN"
# Ab 0.54 (mTLS): hat sich das Backend einmal mit einem Zertifikat aus
# OpenBao gemeldet, gilt das Token für das Backend nicht mehr - dann keine
# Kopie mehr anlegen (zurück nur über "rimperio-hostd mtls-reset").
if [ -f "$CONF_DIR/tls/enforced" ]; then
    rm -f "$INSTALL_DIR/secrets/hostd_token"
else
    ( umask 077; printf '%s\n' "$value" > "$INSTALL_DIR/secrets/hostd_token.tmp" )
    chown "$USERNS_BASE:$BACKEND_GID" "$INSTALL_DIR/secrets/hostd_token.tmp"
    chmod 0640 "$INSTALL_DIR/secrets/hostd_token.tmp"
    mv -f "$INSTALL_DIR/secrets/hostd_token.tmp" "$INSTALL_DIR/secrets/hostd_token"
fi

# --- sudo: genau ein Befehl ---------------------------------------------------
if ensure_sudo; then
    for tty_line in "Defaults:$SVC_USER !requiretty" ""; do
        tmp="$(mktemp)"
        {
            echo "# RIMPERIO Host-Helfer - angelegt von install-hostd.sh."
            echo "# Das Dienstkonto darf genau seinen eigenen root-Teil rufen. Der prüft jede"
            echo "# Anfrage gegen die feste Aktionsliste (rimperio-hostd actions)."
            [ -n "$tty_line" ] && echo "$tty_line"
            echo "$SVC_USER ALL=(root) NOPASSWD: $BIN privileged"
        } > "$tmp"
        if visudo -cf "$tmp" >/dev/null 2>&1; then
            install -m 0440 -o root -g root "$tmp" "$SUDOERS"
            rm -f "$tmp"
            break
        fi
        rm -f "$tmp"
        [ -z "$tty_line" ] && die "Die sudo-Regel wäre ungültig (visudo)."
    done
else
    say "WARNUNG: sudo fehlt - Aktionen mit root (Update, Zusatzdienste) gehen nicht."
fi

# --- polkit: Neustart -------------------------------------------------------
if [ -d /etc/polkit-1 ]; then
    install -d -m 0755 /etc/polkit-1/rules.d
    cat > "$POLKIT_RULE" <<'EOF'
// RIMPERIO Host-Helfer: das Dienstkonto darf den Server neu starten - sonst nichts.
polkit.addRule(function(action, subject) {
    if (subject.user == "rimperio-ops" &&
        (action.id == "org.freedesktop.login1.reboot" ||
         action.id == "org.freedesktop.login1.reboot-multiple-sessions" ||
         action.id == "org.freedesktop.login1.reboot-ignore-inhibit")) {
        return polkit.Result.YES;
    }
});
EOF
    chmod 0644 "$POLKIT_RULE"
    if [ -d /etc/polkit-1/localauthority ]; then   # ältere polkit-Fassungen (pkla)
        install -d -m 0755 /etc/polkit-1/localauthority/50-local.d
        cat > "$POLKIT_PKLA" <<'EOF'
[RIMPERIO Host-Helfer: Neustart]
Identity=unix-user:rimperio-ops
Action=org.freedesktop.login1.reboot;org.freedesktop.login1.reboot-multiple-sessions;org.freedesktop.login1.reboot-ignore-inhibit
ResultAny=yes
ResultInactive=yes
ResultActive=yes
EOF
        chmod 0644 "$POLKIT_PKLA"
    fi
fi

# --- Dienst ---------------------------------------------------------------------
backups="${INSTALL_DIR}-backups"
# Update-Sicherungen (Datenbank-Abzug, .env) gehen nur root etwas an.
[ ! -d "$backups" ] || chmod 700 "$backups"
tmp="$(mktemp)"
# Liegt die Installation unter /home oder /root (etwa ein Checkout zum
# Testen), darf ProtectHome sie nicht verstecken - dann nur schreibgeschützt.
case "$INSTALL_DIR" in
    /home/*|/root/*) protect_home="read-only" ;;
    *) protect_home="yes" ;;
esac
cat > "$tmp" <<EOF
# RIMPERIO Host-Helfer - angelegt von install-hostd.sh.
[Unit]
Description=RIMPERIO Host-Helfer (feste Aktionen für das Backend)
Documentation=file://$INSTALL_DIR/docs/security/hostd.md
After=network-online.target
Before=docker.service

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
ExecStart=$BIN serve
Restart=always
RestartSec=3
RuntimeDirectory=rimperio-hostd
RuntimeDirectoryMode=0755
RuntimeDirectoryPreserve=yes
UMask=0022

# Härtung. NoNewPrivileges geht nicht: der Weg zu root führt über sudo.
# Darum ist der Kreis der Fähigkeiten eng, und alles Langlaufende (Update,
# Datenbank-Umzug, Paketpflege) startet der root-Teil über systemd-run als
# eigene Unit außerhalb dieser Sandbox.
ProtectSystem=strict
# Terminal: Härtung (sshd_config.d), zweiter Faktor für sudo (pam.d,
# users.oath im Einstellungsordner) - schreiben kann dort nur der root-Teil.
ReadWritePaths=$INSTALL_DIR $STATE_DIR $CONF_DIR -$backups -/run/sudo -/var/lib/sudo -/var/log -/etc/ssh/sshd_config.d -/etc/pam.d
ProtectHome=$protect_home
PrivateTmp=yes
# Geräte: nur die üblichen (null, zero, urandom ...) und der TPM - mit ihm
# entschlüsselt systemd-creds die Entsperr-Teile von OpenBao (Stufe 5a).
PrivateDevices=no
DevicePolicy=closed
DeviceAllow=/dev/tpmrm0 rw
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictRealtime=yes
RestrictNamespaces=yes
LockPersonality=yes
SystemCallArchitectures=native
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_AUDIT_WRITE CAP_SYS_RESOURCE CAP_CHOWN CAP_FOWNER CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH

[Install]
WantedBy=multi-user.target
EOF
if ! cmp -s "$tmp" "$UNIT"; then
    install -m 0644 -o root -g root "$tmp" "$UNIT"
    changed="yes"
fi
rm -f "$tmp"

# Entsperren beim Start (Stufe 5a): wartet auf OpenBao, verschlüsselt alte
# Klartext-Schlüssel und entsperrt mit dem TPM. Blockiert den Start nicht.
cat > "$tmp" <<EOF
# RIMPERIO: OpenBao beim Start entsperren - angelegt von install-hostd.sh.
[Unit]
Description=RIMPERIO: OpenBao entsperren (TPM)
Documentation=file://$INSTALL_DIR/docs/security/openbao.md
After=docker.service rimperio-hostd.service network-online.target
Wants=docker.service

[Service]
Type=simple
ExecStart=$BIN bao-unseal --boot --wait 900
TimeoutStartSec=20min
PrivateTmp=yes
ProtectHome=$protect_home

[Install]
WantedBy=multi-user.target
EOF
if ! cmp -s "$tmp" "$UNSEAL_UNIT"; then
    install -m 0644 -o root -g root "$tmp" "$UNSEAL_UNIT"
fi
rm -f "$tmp"

# Host-Schlüssel für systemd-creds (/var/lib/systemd/credential.secret) -
# der Dienst selbst darf /var/lib/systemd nicht schreiben.
if command -v systemd-creds >/dev/null 2>&1; then
    systemd-creds setup >/dev/null 2>&1 || say "WARNUNG: systemd-creds setup fehlgeschlagen - Schlüssel bleiben lesbar in openbao.json."
fi

systemctl daemon-reload
systemctl enable rimperio-hostd.service >/dev/null 2>&1 || true
systemctl enable rimperio-openbao-unseal.service >/dev/null 2>&1 || true
if [ "$changed" = yes ] || ! systemctl is-active --quiet rimperio-hostd.service; then
    systemctl restart rimperio-hostd.service
fi

i=0
while [ $i -lt 20 ]; do
    [ -S "$SOCKET" ] && break
    sleep 0.5
    i=$((i + 1))
done
[ -S "$SOCKET" ] || die "Der Dienst startet nicht (journalctl -u rimperio-hostd)."

# Kommt das Konto wirklich an root heran - und nur an den root-Teil?
if command -v sudo >/dev/null 2>&1; then
    if ! runuser -u "$SVC_USER" -- sudo -n "$BIN" privileged </dev/null >/dev/null 2>&1; then
        # Leere Anfrage = Fehlerantwort, aber nur, wenn sudo durchkam.
        out="$(runuser -u "$SVC_USER" -- sudo -n "$BIN" privileged </dev/null 2>&1 || true)"
        case "$out" in
            *'"ok":false'*) : ;;
            *) say "WARNUNG: sudo-Regel greift nicht: $out" ;;
        esac
    fi
fi
say "Host-Helfer $("$BIN" version | cut -d' ' -f2) läuft (Installation $INSTALL_DIR)."

# Ältere Installationen (vor 0.59): Entsperrschlüssel und Token lagen im
# Klartext in openbao.json - jetzt verschlüsseln (TPM, sonst Host-Schlüssel).
if [ -f "$CONF_DIR/openbao.json" ] && command -v systemd-creds >/dev/null 2>&1; then
    "$BIN" bao-seal bind >/dev/null || say "WARNUNG: OpenBao-Schlüssel nicht verschlüsselt (später: sudo $BIN bao-seal bind)."
fi

# --- Terminal im Browser (SSH) -----------------------------------------------
# Zertifizierungsstelle, sshd-Einstellung, Principals. Fehler hier halten die
# Installation nicht auf - ohne Terminal läuft alles andere weiter.
if [ -z "$TERMINAL_USER" ]; then
    say "Terminal im Browser: kein Konto gefunden. Später: sudo $BIN terminal-user <konto>"
fi
"$BIN" ssh-setup || say "WARNUNG: SSH für das Terminal nicht eingerichtet (siehe oben)."

# --- OpenBao -------------------------------------------------------------------
# Läuft der Container schon (Update), gleich einrichten bzw. entsperren. Sonst
# übernimmt das install.sh nach dem Start des Stacks - oder spätestens das
# Backend, wenn es sich das erste Mal anmeldet.
if command -v curl >/dev/null 2>&1 && curl -fsS -o /dev/null --max-time 3 \
        "http://127.0.0.1:$bao_port/v1/sys/health?sealedcode=200&uninitcode=200" 2>/dev/null; then
    # --no-db: die Datenbank stellt erst install.sh bzw. das Update nach einem
    # gesunden Start um (ein Update kann vorher noch zurückrollen).
    "$BIN" bao-setup --no-db || say "WARNUNG: OpenBao nicht eingerichtet (siehe oben)."
fi
