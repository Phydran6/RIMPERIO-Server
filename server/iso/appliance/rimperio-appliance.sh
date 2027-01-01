#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/iso/appliance/rimperio-appliance.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.15.30.00
# Beschreibung: RIMPERIO-Appliance - gemeinsames Backend fuer den Erststart,
#               den Konsolen-Assistenten und den Web-Assistenten des ISO.
#
#   Installiert vom ISO als /usr/local/sbin/rimperio-appliance:
#
#     firstboot       einmal nach der Installation (rimperio-firstboot.service):
#                     Mindestanforderungen pruefen, Einmalcode erzeugen,
#                     Web-Assistent starten, /etc/issue schreiben
#     check           Mindestanforderungen pruefen (Exit 1 = nicht erfuellt)
#     issue           /etc/issue neu schreiben (Setup-URL + Code bzw. RIMPERIO-URL)
#     console         Konsolen-Assistent (einmal; erste Frage: Einzelserver
#                     oder Cluster-Knoten 1/2)
#     console-loop    Konsolen-Assistent auf tty1 (rimperio-console.service),
#                     bis die Einrichtung abgeschlossen ist - danach normale
#                     Anmeldung (getty)
#     apply DATEI     Einstellungen anwenden und RIMPERIO installieren - DATEI
#                     enthaelt KEY=WERT-Zeilen (siehe validate_answers)
#     credentials     Startpasswort und Backup-Schluessel EINMAL anzeigen
#     finish          Assistent abschliessen: Zugangsdatei loeschen, Web-
#                     Assistent beenden, Port 8443 schliessen
#     status          Stand der Einrichtung
#     recovery        Tresor: Wiederherstellungsschluessel erzeugen und jeden
#                     Teil ablegen (rimperio-hostd bao-recovery assistant)
#     unseal          Tresor mit dem Wiederherstellungsschluessel entsperren,
#                     wenn der Host (TPM) es allein nicht mehr kann
#
#   Konsole und Web schreiben beide dieselbe Antwortdatei und rufen beide
#   "apply" auf - es gibt genau einen Weg, der etwas am System aendert.
#
#   Was der Assistent fragt (Konzept "ISO- und Cluster-Konzept"):
#     Hostname (FQDN), Zeitzone, NTP-Server (Pflicht), Passwort fuer das
#     Betriebssystem-Konto "rimperio" (mind. 20 Zeichen, SSH und Konsole; root
#     bleibt gesperrt), Module (RMM, MDM, LogM - eines, zwei oder alle; beim
#     Beitritt zu einem Cluster gelten die von Knoten 1), Firewall (UFW, Standard aus), Cluster (keiner | neuen anlegen | beitreten - Beitritt auf der
#     Konsole mit dem Beitrittsblock), im Modus "restore" zusaetzlich die
#     Quelle der Sicherung (USB, SMB, NFS oder spaeter im Browser hochladen).
#     Gesucht wird mit restore_find.py; nach dem Backup-Schluessel des alten
#     Servers fragt erst RIMPERIO.
#
#   Das Netzwerk fragt schon der Installer (DHCP, statisch, VLAN).
# ---------------------------------------------------------------------------

set -o pipefail
umask 077

STATE=/etc/rimperio-appliance
LOG=/var/log/rimperio-appliance.log
SRC=/opt/rimperio-iso/src
INSTALL_DIR=/opt/rimperio
DATA_MNT=/srv/rimperio
WIZARD_PORT=8443
ANSWERS="$STATE/answers"
CODE_HASH="$STATE/setup-code.sha256"
CODE_PLAIN="$STATE/setup-code"
CREDS="$STATE/zugang.txt"
# Der Einmalcode verfaellt nach Abschluss oder nach 24 Stunden; die Konsole
# zeigt dann einen neuen (cmd_issue).
CODE_TTL=86400

# Mindestanforderungen (offener Punkt im Konzept - hier der Vorschlag):
# 2 vCPU, 4 GiB RAM, Systemplatte 30 GB, Datenplatte 40 GB. Gemessen wird hier
# das Dateisystem / - ohne ESP und /boot bleiben von 30 GB mindestens 25 GB.
MIN_CPU=2
MIN_RAM_MB=3800
MIN_SYS_GB=25
MIN_DATA_GB=40

# Gleiche Regeln wie im Cluster-Werkzeug: keine Leerzeichen, keine
# Sonderzeichen ausser Punkt und Bindestrich.
FQDN_RE='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$'

log()  { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }
say()  { printf '%s\n' "$*"; log "$*"; }
die()  { say "FEHLER: $*"; exit 1; }

mode() { cat "$STATE/install-mode" 2>/dev/null || echo deploy; }
done_marker() { [ -f "$STATE/done" ]; }
finished() { [ -f "$STATE/finished" ]; }
CLUSTER_TOOL="$INSTALL_DIR/server/cluster/rimperio-cluster.sh"
HOSTD_BIN=/usr/local/lib/rimperio/rimperio-hostd
RESTORE_FIND=/usr/local/lib/rimperio-appliance/restore_find.py

primary_ip() {
    ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}'
}

# =============================================================================
# Mindestanforderungen
# =============================================================================
cmd_check() {
    local ok=0 cpu ram sys data
    cpu="$(nproc 2>/dev/null || echo 0)"
    ram="$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo)"
    sys="$(df -BG --output=size / 2>/dev/null | tail -n1 | tr -dc '0-9')"
    data="$(df -BG --output=size "$DATA_MNT" 2>/dev/null | tail -n1 | tr -dc '0-9')"
    _row() { if [ "$2" = ok ]; then printf '  [OK]    %s\n' "$1"; else printf '  [FEHLT] %s\n' "$1"; ok=1; fi; }
    [ "$(uname -m)" = x86_64 ] && _row "Architektur x86_64" ok || _row "Architektur x86_64 (ist: $(uname -m))" no
    [ "$cpu" -ge "$MIN_CPU" ] && _row "CPU: $cpu Kerne (mind. $MIN_CPU)" ok || _row "CPU: $cpu Kerne (mind. $MIN_CPU)" no
    [ "$ram" -ge "$MIN_RAM_MB" ] && _row "RAM: $ram MB (mind. 4 GB)" ok || _row "RAM: $ram MB (mind. 4 GB)" no
    [ "${sys:-0}" -ge "$MIN_SYS_GB" ] && _row "Systemplatte: ${sys} GB (mind. $MIN_SYS_GB)" ok || _row "Systemplatte: ${sys:-?} GB (mind. $MIN_SYS_GB)" no
    if mountpoint -q "$DATA_MNT"; then
        [ "${data:-0}" -ge "$MIN_DATA_GB" ] && _row "Datenplatte $DATA_MNT: ${data} GB XFS (mind. $MIN_DATA_GB)" ok \
            || _row "Datenplatte $DATA_MNT: ${data:-?} GB (mind. $MIN_DATA_GB)" no
    else
        _row "Datenplatte unter $DATA_MNT eingehaengt" no
    fi
    [ -n "$(primary_ip)" ] && _row "Netzwerk: $(primary_ip)" ok || _row "Netzwerk: keine Adresse mit Standardroute" no
    return $ok
}

# =============================================================================
# Einmalcode und /etc/issue
# =============================================================================
new_code() {
    # 8 Zeichen ohne verwechselbare (0/O, 1/I/L): 32^8 = 2^40 Moeglichkeiten,
    # dazu Sperre nach Fehlversuchen im Web-Assistenten.
    local alphabet='23456789ABCDEFGHJKMNPQRSTUVWXYZ' code="" i byte
    for i in 1 2 3 4 5 6 7 8; do
        byte=$(( $(od -An -N1 -tu1 /dev/urandom) % 31 ))
        code+="${alphabet:$byte:1}"
        [ "$i" = 4 ] && code+="-"
    done
    printf '%s' "$code" > "$CODE_PLAIN"
    printf '%s' "$code" | sha256sum | cut -d' ' -f1 > "$CODE_HASH"
    chmod 600 "$CODE_PLAIN" "$CODE_HASH"
}

code_expired() {
    [ -f "$CODE_HASH" ] || return 0
    [ $(( $(date +%s) - $(stat -c %Y "$CODE_HASH") )) -ge "$CODE_TTL" ]
}

cmd_issue() {
    local ip; ip="$(primary_ip)"
    if ! finished && ! done_marker && code_expired; then
        new_code
        log "Einmalcode erneuert (abgelaufen)"
    fi
    {
        echo ""
        echo "  RIMPERIO Appliance  ($(cat "$SRC/VERSION" 2>/dev/null || echo '?'))   \\n  \\l"
        echo ""
        if finished || done_marker; then
            local url; url="$(grep -E '^SITE_URL=' "$INSTALL_DIR/.env" 2>/dev/null | cut -d= -f2-)"
            echo "  RIMPERIO:   ${url:-http://${ip:-<keine Adresse>}}"
            echo "  Direkt:     http://${ip:-<keine Adresse>}"
            echo "  Cluster:    sudo bash $CLUSTER_TOOL status"
            vault_issue_line
            done_marker && ! finished && echo "  Zugangsdaten noch nicht bestaetigt - Assistent im Browser oder hier mit Enter."
        elif [ -f "$STATE/check-failed" ]; then
            echo "  Die Mindestanforderungen sind nicht erfuellt:"
            sed 's/^/  /' "$STATE/check-failed"
            echo ""
            echo "  VM anpassen und neu starten - oder auf der Konsole mit Enter fortfahren."
        else
            echo "  Einrichtung im Browser:  https://${ip:-<keine Adresse>}:${WIZARD_PORT}"
            echo "  Einmalcode:              $(cat "$CODE_PLAIN" 2>/dev/null)"
            echo ""
            echo "  (Zertifikat ist selbst signiert - der Browser fragt einmal nach.)"
            echo "  Oder hier auf der Konsole weiter: Enter druecken."
            [ "$(mode)" = restore ] && echo "  Modus: Wiederherstellung aus einer Sicherung."
        fi
        echo ""
    } > /etc/issue
    # Laufende Anmeldeaufforderungen neu zeichnen.
    command -v agetty >/dev/null && agetty --reload 2>/dev/null || true
}

# =============================================================================
# Erststart
# =============================================================================
cmd_firstboot() {
    mkdir -p "$STATE"; chmod 700 "$STATE"
    log "Erststart"
    if [ -f "$STATE/test-mode" ]; then
        # QEMU-Boottest im Release-Workflow: nur pruefen, ob das installierte
        # System startet und dieser Dienst laeuft - ohne Internet, ohne Docker.
        cmd_check > "$STATE/check-result" 2>&1 || true
        # userns-remap steht ab Werk in /etc/docker/daemon.json (user-data):
        # Docker startet spaeter gleich mit verschobenen UIDs.
        local userns=off tpm=no tools=no
        grep -q '"userns-remap"' /etc/docker/daemon.json 2>/dev/null && userns=on
        # TPM 2.0 (Entsperren des Tresors beim Start, ab 0.59) und die
        # Werkzeuge dazu - der QEMU-Test haengt swtpm an.
        [ -e /dev/tpmrm0 ] && tpm=yes
        command -v tpm2_getcap >/dev/null 2>&1 && command -v qrencode >/dev/null 2>&1 && tools=yes
        echo "RIMPERIO-FIRSTBOOT-OK $(cat "$SRC/VERSION" 2>/dev/null) userns=$userns tpm=$tpm tpm2tools=$tools" > /dev/ttyS0 2>/dev/null || true
        systemctl disable rimperio-firstboot.service >/dev/null 2>&1 || true
        return 0
    fi
    # Zeit: NTP ist Pflicht. timesyncd laeuft ab Werk; hier nur sicherstellen.
    timedatectl set-ntp true >/dev/null 2>&1 || true
    if cmd_check > "$STATE/check-result" 2>&1; then
        rm -f "$STATE/check-failed"
    else
        grep FEHLT "$STATE/check-result" > "$STATE/check-failed"
    fi
    [ -f "$CODE_HASH" ] || new_code
    make_wizard_cert
    if [ ! -f "$STATE/check-failed" ]; then
        systemctl enable --now rimperio-webwizard.service >/dev/null 2>&1 || log "Web-Assistent startet nicht"
    fi
    cmd_issue
    systemctl disable rimperio-firstboot.service >/dev/null 2>&1 || true
}

make_wizard_cert() {
    [ -s "$STATE/wizard.key" ] && return 0
    local ip; ip="$(primary_ip)"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 \
        -subj "/CN=RIMPERIO Einrichtung" \
        -addext "subjectAltName=IP:${ip:-127.0.0.1},DNS:$(hostname)" \
        -keyout "$STATE/wizard.key" -out "$STATE/wizard.crt" >/dev/null 2>&1 \
        || die "Zertifikat fuer den Web-Assistenten nicht erzeugt"
    chmod 600 "$STATE/wizard.key"
}

# =============================================================================
# Antworten pruefen
# =============================================================================
declare -A A=()

read_answers() {
    local file="$1" line key val
    [ -f "$file" ] || die "Antwortdatei fehlt: $file"
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in ''|'#'*) continue ;; esac
        key="${line%%=*}"; val="${line#*=}"
        [[ "$key" =~ ^[a-z_]{1,32}$ ]] || die "Ungueltiger Schluessel in der Antwortdatei"
        A[$key]="$val"
    done < "$file"
}

validate_answers() {
    local fqdn="${A[fqdn]:-}" tz="${A[timezone]:-}" ntp="${A[ntp]:-}" s
    fqdn="${fqdn,,}"
    [[ "$fqdn" =~ $FQDN_RE ]] && [ ${#fqdn} -le 253 ] || die "Hostname muss ein vollstaendiger Name sein (z. B. rimperio-n1.firma.local)."
    A[fqdn]="$fqdn"
    [[ "$tz" =~ ^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+){0,2}$ ]] && [ -f "/usr/share/zoneinfo/$tz" ] || die "Unbekannte Zeitzone: $tz"
    [ -n "$ntp" ] || die "Mindestens ein NTP-Server ist Pflicht."
    for s in $ntp; do
        [[ "${s,,}" =~ $FQDN_RE || "$s" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "Ungueltiger NTP-Server: $s"
    done
    # Leer = alle (auch beim Beitritt: dort kommt die Auswahl von Knoten 1).
    A[modules]="${A[modules]:-rmm,mdm,logs}"
    [[ "${A[modules]}" =~ ^(rmm|mdm|logs)(,(rmm|mdm|logs)){0,2}$ ]] || die "Module: rmm, mdm, logs - eines, zwei oder alle (mit Komma)."
    case "${A[ufw]:-off}" in on|off) ;; *) die "Firewall: on oder off" ;; esac
    case "${A[cluster]:-none}" in none|create|join) ;; *) die "Cluster: none, create oder join" ;; esac
    local pw="${A[os_password]:-}"
    if [ -n "$pw" ]; then
        [ ${#pw} -ge 20 ] || die "Das Passwort fuer das Konto rimperio braucht mindestens 20 Zeichen."
        [[ "$pw" =~ [A-Za-z] && "$pw" =~ [0-9] ]] || die "Das Passwort braucht Buchstaben und Ziffern."
        [[ "$pw" =~ ^[[:print:]]+$ ]] || die "Das Passwort enthaelt unzulaessige Zeichen."
    elif [ ! -f "$STATE/os-password-set" ]; then
        die "Ein Passwort fuer das Konto rimperio ist Pflicht (mind. 20 Zeichen)."
    fi
    case "${A[restore_source]:-none}" in
        none|upload) ;;
        usb) ;;
        smb) [[ "${A[restore_path]:-}" =~ ^//[A-Za-z0-9._-]+/[A-Za-z0-9._/$-]+$ ]] || die "SMB-Pfad: //server/freigabe/ordner" ;;
        nfs) [[ "${A[restore_path]:-}" =~ ^[A-Za-z0-9._-]+:/[A-Za-z0-9._/-]+$ ]] || die "NFS-Pfad: server:/export/ordner" ;;
        *) die "Unbekannte Quelle der Sicherung" ;;
    esac
    return 0
}

# =============================================================================
# Anwenden
# =============================================================================
wait_ntp() {
    local i
    for i in $(seq 1 90); do
        [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && return 0
        sleep 2
    done
    return 1
}

apply_system() {
    local fqdn="${A[fqdn]}" short
    short="${fqdn%%.*}"
    say "Hostname: $fqdn"
    hostnamectl set-hostname "$short" || die "Hostname nicht gesetzt"
    if grep -q '^127\.0\.1\.1' /etc/hosts; then
        sed -i "s/^127\.0\.1\.1.*/127.0.1.1 $fqdn $short/" /etc/hosts
    else
        echo "127.0.1.1 $fqdn $short" >> /etc/hosts
    fi
    say "Zeitzone: ${A[timezone]}"
    timedatectl set-timezone "${A[timezone]}" || die "Zeitzone nicht gesetzt"
    say "NTP: ${A[ntp]}"
    mkdir -p /etc/systemd/timesyncd.conf.d
    printf '[Time]\nNTP=%s\n' "${A[ntp]}" > /etc/systemd/timesyncd.conf.d/rimperio.conf
    chmod 644 /etc/systemd/timesyncd.conf.d/rimperio.conf
    timedatectl set-ntp true
    systemctl restart systemd-timesyncd
    say "Warte auf die Zeitsynchronisierung (bis 3 Minuten) ..."
    wait_ntp || die "Keine Zeitsynchronisierung mit ${A[ntp]} - NTP ist Pflicht (Cluster, Sicherungen, Protokolle). Anderen Server eintragen oder UDP 123 freigeben."
    say "Zeit ist synchron."
    if [ -n "${A[os_password]:-}" ]; then
        # Nur der Hash geht an chpasswd; der Klartext bleibt nirgends liegen.
        local hash
        hash="$(printf '%s' "${A[os_password]}" | openssl passwd -6 -stdin)" || die "Passwort nicht gesetzt"
        printf 'rimperio:%s\n' "$hash" | chpasswd -e || die "Passwort nicht gesetzt"
        passwd -l root >/dev/null 2>&1 || true
        touch "$STATE/os-password-set"
        say "Passwort fuer das Konto rimperio gesetzt (root bleibt gesperrt)."
    fi
}

apply_install() {
    [ -f "$SRC/install.sh" ] || die "RIMPERIO-Quellen fehlen unter $SRC"
    say "Module: ${A[modules]}"
    say "RIMPERIO wird installiert (Docker, Container) - das dauert einige Minuten ..."
    RIMPERIO_DIR="$INSTALL_DIR" bash "$SRC/install.sh" -y --no-addons --modules "${A[modules]}" \
        --domain "${A[fqdn]}" --tls internal >> "$LOG" 2>&1 \
        || die "Installation fehlgeschlagen - Einzelheiten in $LOG"
    say "RIMPERIO laeuft."
}

apply_firewall() {
    if [ "${A[ufw]:-off}" != on ]; then
        say "Firewall (UFW): aus (Standard)."
        return 0
    fi
    command -v ufw >/dev/null || die "ufw ist nicht installiert"
    local logs=0
    [[ ",${A[modules]:-rmm,mdm,logs}," == *,logs,* ]] && logs=1
    say "Firewall (UFW): an - SSH, HTTP/HTTPS, $([ "$logs" = 1 ] && echo 'Syslog, ')Cluster."
    ufw --force reset >/dev/null
    ufw default deny incoming >/dev/null
    ufw default allow outgoing >/dev/null
    ufw allow 22/tcp >/dev/null
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
    ufw allow 8444/tcp >/dev/null   # Oberflaeche der FRITZ!Box (eigener Port)
    if [ "$logs" = 1 ]; then        # nur mit dem Modul LogM
        ufw allow 514/udp >/dev/null
        ufw allow 514/tcp >/dev/null
    fi
    # VRRP zwischen den Knoten (Netzmodus vip); im Netzmodus dns ungenutzt.
    ufw allow proto vrrp from any to 224.0.0.18 >/dev/null 2>&1 || true
    # Der Web-Assistent braucht seinen Port, bis "finish" ihn schliesst.
    finished || ufw allow "$WIZARD_PORT/tcp" >/dev/null
    ufw --force enable >/dev/null
}

RESTORE_MNT=/mnt/rimperio-restore
USB_DEVS=/dev/disk/by-id

restore_cleanup() {
    # Laeuft auch im Fehlerfall (EXIT-Falle in cmd_apply): nichts bleibt eingehaengt.
    local m
    rm -f "$STATE/smb.cred"
    for m in "$RESTORE_MNT" "$RESTORE_MNT"-*; do
        mountpoint -q "$m" 2>/dev/null && { umount "$m" || umount -l "$m" || true; }
    done
    return 0
}

apply_restore_source() {
    local src="${A[restore_source]:-none}" mnt="$RESTORE_MNT" dev seen="" vol out rc line
    local ro=ro,nosuid,nodev,noexec
    local -a from=()
    [ "$src" = none ] || [ "$src" = upload ] && return 0
    mkdir -p "$mnt"
    case "$src" in
        usb)
            # Alle USB-Datentraeger: Der erste ist oft der Stick mit diesem ISO.
            # Partitionen zuerst, dann Sticks ohne Partitionstabelle.
            for dev in "$USB_DEVS"/usb-*-part* "$USB_DEVS"/usb-*; do
                [ -e "$dev" ] || continue
                dev="$(readlink -f "$dev")"
                case " $seen " in *" $dev "*) continue ;; esac
                seen+=" $dev"
                mkdir -p "$mnt-${#from[@]}"
                mount -o "$ro" "$dev" "$mnt-${#from[@]}" 2>/dev/null && from+=("$mnt-${#from[@]}")
            done
            [ "${#from[@]}" -gt 0 ] || die "Kein lesbarer USB-Datentraeger gefunden." ;;
        smb)
            apt-get install -y -qq cifs-utils >> "$LOG" 2>&1 || die "cifs-utils fehlt"
            printf 'username=%s\npassword=%s\n' "${A[restore_user]:-guest}" "${A[restore_pass]:-}" > "$STATE/smb.cred"
            mount -t cifs -o "$ro,credentials=$STATE/smb.cred" "${A[restore_path]}" "$mnt" || die "SMB-Freigabe nicht erreichbar"
            rm -f "$STATE/smb.cred"
            from=("$mnt") ;;
        nfs)
            apt-get install -y -qq nfs-common >> "$LOG" 2>&1 || die "nfs-common fehlt"
            mount -t nfs -o "$ro" "${A[restore_path]}" "$mnt" || die "NFS-Freigabe nicht erreichbar"
            from=("$mnt") ;;
    esac
    vol="$(docker volume inspect -f '{{.Mountpoint}}' "$(docker volume ls -q | grep -E '(^|_)backup_data$' | head -n1)" 2>/dev/null)"
    [ -n "$vol" ] && [ -d "$vol" ] || die "Sicherungsverzeichnis von RIMPERIO nicht gefunden"
    say "Suche Sicherungen ..."
    out="$(python3 "$RESTORE_FIND" "$vol" "${from[@]}" 2>&1)"; rc=$?
    while IFS= read -r line; do say "$line"; done <<< "$out"
    restore_cleanup
    [ "$rc" -eq 0 ] || die "Es wurde keine Sicherung uebernommen (Gruende oben)."
}

write_credentials() {
    local pw key
    pw="$(grep -E '^RIMPERIO_ADMIN_INITIAL_PASSWORD=' "$INSTALL_DIR/.env" | cut -d= -f2-)"
    key="$(grep -E '^RIMPERIO_BACKUP_KEY_INITIAL=' "$INSTALL_DIR/.env" | cut -d= -f2-)"
    {
        echo "RIMPERIO - Zugangsdaten ($(date '+%F %T'), $(hostname -f 2>/dev/null || hostname))"
        echo ""
        echo "Adresse:          https://${A[fqdn]}  (oder http://$(primary_ip))"
        echo "Module:           ${A[modules]}  (aenderbar unter Einstellungen -> Module)"
        echo "Benutzer:         admin"
        echo "Startpasswort:    $pw"
        echo "                  (muss bei der ersten Anmeldung geaendert werden)"
        echo ""
        echo "Backup-Schluessel: $key"
        echo "                  Jede Sicherung ist damit verschluesselt. Ohne ihn"
        echo "                  laesst sich keine Sicherung auf einem neuen Server"
        echo "                  zurueckspielen. Sicher aufbewahren (Passwortmanager)."
    } > "$CREDS"
    chmod 600 "$CREDS"
}

cmd_apply() {
    local file="${1:-$ANSWERS}"
    exec 9> "$STATE/apply.lock"
    flock -n 9 || die "Die Einrichtung laeuft bereits."
    done_marker && die "Die Einrichtung ist schon abgeschlossen."
    read_answers "$file"
    # Antwortdateien des Web-Assistenten enthalten Passwoerter: sofort weg.
    case "$file" in "$STATE"/answers.*) rm -f -- "$file" ;; esac
    # Scheitert ein Schritt, sieht der Web-Assistent "failed" statt ewig "running".
    trap 'rc=$?; restore_cleanup; [ "$rc" -ne 0 ] && echo failed > "$STATE/apply-state"' EXIT
    validate_answers
    # Antworten ohne Passwoerter aufheben (fuer "status" und zur Nachsicht).
    local k
    for k in fqdn timezone ntp modules ufw cluster restore_source restore_path; do
        [ -n "${A[$k]:-}" ] && printf '%s=%s\n' "$k" "${A[$k]}"
    done > "$ANSWERS"
    echo running > "$STATE/apply-state"
    apply_system
    apply_install
    apply_firewall
    [ "$(mode)" = restore ] && apply_restore_source
    write_credentials
    case "${A[cluster]:-none}" in
        create) say "Cluster: auf der Konsole 'sudo bash $CLUSTER_TOOL init' - gibt den Beitrittsblock fuer Knoten 2 aus." ;;
        join)   say "Cluster: auf der Konsole 'sudo bash $CLUSTER_TOOL join' und den Beitrittsblock von Knoten 1 einfuegen." ;;
    esac
    touch "$STATE/done"
    echo "done" > "$STATE/apply-state"
    cmd_issue
    say "Einrichtung abgeschlossen."
}

cmd_credentials() {
    [ -f "$CREDS" ] || { echo "Die Zugangsdaten wurden schon angezeigt und geloescht."; return 1; }
    cat "$CREDS"
}

cmd_finish() {
    done_marker || die "Die Einrichtung ist noch nicht abgeschlossen."
    if [ -f "$CREDS" ]; then
        shred -u "$CREDS" 2>/dev/null || rm -f "$CREDS"
    fi
    rm -f "$CODE_PLAIN" "$CODE_HASH" "$STATE/wizard.key" "$STATE/wizard.crt"
    touch "$STATE/finished"
    command -v ufw >/dev/null && ufw delete allow "$WIZARD_PORT/tcp" >/dev/null 2>&1 || true
    cmd_issue
    say "Assistent beendet."
    # Der Web-Assistent ruft "finish" selbst auf - darum zuletzt und ohne Warten.
    systemctl disable rimperio-webwizard.service >/dev/null 2>&1 || true
    systemctl --no-block stop rimperio-webwizard.service >/dev/null 2>&1 || true
}

cmd_status() {
    echo "Modus:       $(mode)"
    echo "Einrichtung: $(cat "$STATE/apply-state" 2>/dev/null || echo offen)"
    [ -f "$STATE/check-result" ] && cat "$STATE/check-result"
    return 0
}

# =============================================================================
# Konsolen-Assistent
# =============================================================================
ask() {
    local prompt="$1" def="${2:-}" v
    if [ -n "$def" ]; then read -r -p "  $prompt [$def]: " v; else read -r -p "  $prompt: " v; fi
    printf '%s' "${v:-$def}"
}

# vault_issue_line: Hinweis in /etc/issue, wenn der Tresor Hilfe braucht.
vault_issue_line() {
    [ -x "$HOSTD_BIN" ] || return 0
    local st
    st="$(timeout 15 "$HOSTD_BIN" bao-status 2>/dev/null)" || return 0
    case "$(printf '%s' "$st" | python3 -c 'import json,sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
if d.get("sealed"):
    print("sealed")
elif d.get("initialized") and not (d.get("recovery") or {}).get("configured") and not d.get("cluster"):
    print("norecovery")' 2>/dev/null)" in
        sealed)     echo "  TRESOR VERSIEGELT: sudo rimperio-appliance unseal (Wiederherstellungsschluessel)" ;;
        norecovery) echo "  Tresor:     noch kein Wiederherstellungsschluessel - sudo rimperio-appliance recovery" ;;
    esac
}

cmd_recovery() {
    [ -x "$HOSTD_BIN" ] || { echo "rimperio-hostd fehlt ($HOSTD_BIN)" >&2; return 1; }
    "$HOSTD_BIN" bao-recovery assistant
    cmd_issue >/dev/null 2>&1 || true
}

cmd_unseal() {
    [ -x "$HOSTD_BIN" ] || { echo "rimperio-hostd fehlt ($HOSTD_BIN)" >&2; return 1; }
    "$HOSTD_BIN" bao-unseal
    cmd_issue >/dev/null 2>&1 || true
}

# ask_modules: RMM, MDM, LogM - Ausgabe wie in der Antwortdatei (rmm,mdm,logs).
# Die Fragen gehen nach stderr, die Auswahl nach stdout.
ask_modules() {
    local answer out
    {
        echo ""
        echo "  Welche Module sollen laufen? Eines, zwei oder alle:"
        echo ""
        echo "    1) RMM   Rechner und Netz (Agents, Alarme, Updates, Fernzugriff, SNMP, Proxmox, NAS)"
        echo "    2) MDM   Handys und Tablets, Kindersicherung"
        echo "    3) LogM  Logmanagement (Syslog-Empfang, Logs der Rechner)"
        echo ""
    } >&2
    while :; do
        answer="$(ask 'Auswahl, z. B. 2 oder 1 3' '1 2 3')"
        out=""
        [[ "$answer" == *1* ]] && out+=",rmm"
        [[ "$answer" == *2* ]] && out+=",mdm"
        [[ "$answer" == *3* ]] && out+=",logs"
        [ -n "$out" ] && break
        echo "  Bitte mindestens ein Modul waehlen (1, 2, 3)." >&2
    done
    printf '%s' "${out#,}"
}

cmd_console() {
    local modules="" fqdn tz ntp ufw cluster rsrc rpath ruser rpass tmp
    clear
    echo ""
    echo "  RIMPERIO Einrichtung (Konsole)"
    echo "  =============================="
    echo ""
    if done_marker; then
        echo "  Die Einrichtung ist abgeschlossen."
        if [ -f "$CREDS" ]; then
            echo ""; cmd_credentials | sed 's/^/  /'; echo ""
            read -r -p "  Notiert? Dann Enter - die Datei wird geloescht. " _
        fi
        finished || cmd_finish
        if [ -x "$HOSTD_BIN" ] && [ "$(vault_issue_line)" != "" ]; then
            echo ""
            vault_issue_line
            if [ "$(ask 'Jetzt einen Wiederherstellungsschluessel fuer den Tresor einrichten? (ja/nein)' ja)" = ja ]; then
                cmd_recovery || true
            fi
        fi
        return 0
    fi
    if [ -f "$STATE/check-failed" ]; then
        echo "  Achtung - Mindestanforderungen nicht erfuellt:"; sed 's/^/  /' "$STATE/check-failed"; echo ""
        [ "$(ask 'Trotzdem fortfahren? (ja/nein)' nein)" = ja ] || return 1
    fi
    # Erste Frage: Betriebsart - erst danach geht es weiter.
    echo "  Wie soll dieser Server betrieben werden?"
    echo ""
    echo "    1) Einzelserver (Standalone)"
    echo "    2) Cluster - Knoten 1 (neuen Cluster anlegen)"
    echo "    3) Cluster - Knoten 2 (einem Cluster beitreten, Beitrittsblock von Knoten 1 bereithalten)"
    echo ""
    while :; do
        case "$(ask 'Auswahl (1/2/3)' 1)" in
            1) cluster="none"; break ;;
            2) cluster="create"; break ;;
            3) cluster="join"; break ;;
            *) echo "  Bitte 1, 2 oder 3." ;;
        esac
    done
    if [ "$cluster" = join ]; then
        echo "  Module (RMM, MDM, LogM): wie auf Knoten 1."
    else
        modules="$(ask_modules)"
    fi
    echo ""
    fqdn="$(ask 'Hostname (FQDN, z. B. rimperio-n1.firma.local)' "$(hostname -f 2>/dev/null)")"
    tz="$(ask 'Zeitzone' 'Europe/Berlin')"
    ntp="$(ask 'NTP-Server (Pflicht, mehrere mit Leerzeichen)' 'ntp.ubuntu.com')"
    local pw1 pw2
    while :; do
        read -r -s -p "  Passwort fuer das Konto 'rimperio' (SSH/Konsole, mind. 20 Zeichen): " pw1; echo
        read -r -s -p "  Wiederholen: " pw2; echo
        [ "$pw1" = "$pw2" ] && [ ${#pw1} -ge 20 ] && break
        echo "  Stimmt nicht ueberein oder kuerzer als 20 Zeichen."
    done
    ufw="$(ask 'Firewall UFW einschalten? (on/off)' off)"
    if [ "$(mode)" = restore ]; then
        echo ""
        echo "  Sicherung holen von: usb | smb | nfs | upload (spaeter im Browser)"
        rsrc="$(ask 'Quelle' upload)"
        case "$rsrc" in
            smb) rpath="$(ask 'Freigabe (//server/freigabe/ordner)')"; ruser="$(ask 'Benutzer')"
                 read -r -s -p "  Passwort: " rpass; echo ;;
            nfs) rpath="$(ask 'Export (server:/export/ordner)')" ;;
        esac
    fi
    tmp="$(mktemp "$STATE/answers.XXXXXX")"
    {
        echo "fqdn=$fqdn"; echo "timezone=$tz"; echo "ntp=$ntp"; echo "ufw=$ufw"; echo "cluster=$cluster"
        [ -n "$modules" ] && echo "modules=$modules"
        echo "os_password=$pw1"
        [ -n "${rsrc:-}" ] && echo "restore_source=$rsrc"
        [ -n "${rpath:-}" ] && echo "restore_path=$rpath"
        [ -n "${ruser:-}" ] && echo "restore_user=$ruser"
        [ -n "${rpass:-}" ] && echo "restore_pass=$rpass"
    } > "$tmp"
    echo ""
    ( cmd_apply "$tmp" ); local rc=$?
    rm -f "$tmp"
    if [ $rc -ne 0 ]; then
        echo ""
        echo "  Fehlgeschlagen. Letzte Zeilen aus $LOG:"
        tail -n 20 "$LOG" | sed 's/^/    /'
        echo ""
        echo "  Nochmal versuchen: Enter - der Assistent startet von vorn."
        return 1
    fi
    echo ""
    cmd_credentials | sed 's/^/  /'
    echo ""
    read -r -p "  Notiert? Dann Enter - die Zugangsdaten werden geloescht. " _
    cmd_finish
    case "$cluster" in
        create) echo ""; bash "$CLUSTER_TOOL" init ;;
        join)   echo ""; bash "$CLUSTER_TOOL" join ;;
        *)
            # Einzelserver: gleich den Wiederherstellungsschluessel fuer den
            # Tresor (im Cluster erzeugt ihn der fuehrende Knoten danach).
            if [ -x "$HOSTD_BIN" ] && [ -n "$(vault_issue_line)" ]; then
                echo ""
                echo "  Der Tresor (OpenBao) entsperrt sich beim Start ueber den TPM. Fuer den Notfall"
                echo "  (anderer Rechner, TPM getauscht) braucht es einen Wiederherstellungsschluessel."
                if [ "$(ask 'Jetzt einrichten? (ja/nein)' ja)" = ja ]; then
                    cmd_recovery || true
                fi
            fi ;;
    esac
}

# tty1 bis zum Abschluss: Hinweis zeigen, auf Enter warten, Assistent starten.
# Ein Abbruch (Strg+C, Fehler) fuehrt zurueck an den Anfang - nie in eine Shell.
cmd_console_loop() {
    trap '' INT QUIT TSTP
    while ! finished; do
        clear
        cmd_issue
        sed -e 's/\\n.*//' -e 's/\\l//' /etc/issue
        read -r -p "  Enter = Einrichtung auf der Konsole " _ || sleep 5
        ( trap - INT; cmd_console ) || read -r -p "  Enter = zurueck " _ || true
    done
    systemctl disable rimperio-console.service >/dev/null 2>&1 || true
    systemctl --no-block start getty@tty1.service >/dev/null 2>&1 || true
}

# =============================================================================
case "${1:-}" in
    firstboot)   cmd_firstboot ;;
    check)       cmd_check ;;
    issue)       cmd_issue ;;
    apply)       shift; cmd_apply "${1:-$ANSWERS}" ;;
    credentials) cmd_credentials ;;
    finish)      cmd_finish ;;
    console)     cmd_console ;;
    console-loop) cmd_console_loop ;;
    status)      cmd_status ;;
    recovery)    cmd_recovery ;;
    unseal)      cmd_unseal ;;
    *) sed -n '/^#   Installiert/,/^#   Konsole und Web/p' "$0" | sed 's/^#//'; exit 2 ;;
esac
