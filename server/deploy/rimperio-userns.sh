#!/bin/bash
# ==============================================================================
# Datei:        server/deploy/rimperio-userns.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.21.23.10.00
# Beschreibung: User-Namespace-Remapping von Docker (userns-remap) fuer
#               RIMPERIO: root in einem Container ist damit auf dem Host ein
#               gewoehnliches, unbekanntes Konto (z. B. UID 165536).
#
#   rimperio-userns.sh status               Stand anzeigen
#   rimperio-userns.sh base                 UID-Versatz ausgeben (0 = aus)
#   rimperio-userns.sh fresh                bei leerem Docker einschalten
#                                           (Installer, ISO) - sonst nichts tun
#   rimperio-userns.sh fix-perms <dir>      Host-Dateien, die Container lesen,
#                                           dem Versatz anpassen (idempotent)
#   rimperio-userns.sh enable  <dir> [-y]   laufende Installation umstellen:
#                                           Images und Volumes werden mit
#                                           verschobenen Besitzern uebernommen
#   rimperio-userns.sh disable <dir> [-y]   zurueck (gleicher Weg, rueckwaerts)
#   rimperio-userns.sh cleanup <dir> [-y]   alte Volumes der Gegenseite loeschen
#
#   Rueckgabewerte: 0 ok, 1 Fehler, 2 Aufruf falsch, 3 uebersprungen
#   (fresh: Docker nicht leer), 4 kein Docker.
#
#   Warum userns-remap und nicht rootless Docker: Rootless Docker verliert bei
#   veroeffentlichten Ports die Absender-Adresse (rootlesskit) - fuer einen
#   Syslog-Empfaenger ist die aber das Wichtigste. Der Docker-Dienst selbst
#   bleibt root; ihn erreichen nur root, der Host-Helfer und der Socket Proxy.
# ==============================================================================
set -euo pipefail

DAEMON_JSON="${RIMPERIO_DAEMON_JSON:-/etc/docker/daemon.json}"
APP_UID=10020          # Backend (server/backend/entrypoint.sh)
LINK_UID=10001         # cluster-peer (server/cluster)
MARK_FILE="/etc/rimperio-userns.state"

say()  { echo "[userns] $*"; }
warn() { echo "[userns] WARNUNG: $*" >&2; }
die()  { echo "[userns] FEHLER: $*" >&2; exit 1; }

need_root() { [ "$(id -u)" = 0 ] || die "bitte als root (sudo)"; }
have_docker() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }

# Versatz, mit dem Docker gerade laeuft (0 = ohne Remapping). Massgeblich ist
# der laufende Dienst: bei aktivem Remapping heisst sein Datenordner
# <data-root>/<uid>.<gid>.
running_base() {
    local info root b
    info="$(docker info --format '{{json .SecurityOptions}}|{{.DockerRootDir}}' 2>/dev/null)" || { echo 0; return; }
    case "$info" in
        *name=userns*)
            root="${info#*|}"; b="${root##*/}"; b="${b%%.*}"
            [[ "$b" =~ ^[0-9]+$ ]] && echo "$b" || echo 0 ;;
        *) echo 0 ;;
    esac
}

# Versatz laut daemon.json und /etc/subuid - auch ohne laufenden Docker.
configured_base() {
    local user line
    user="$(python3 - "$DAEMON_JSON" <<'PY' 2>/dev/null
import json, sys
try:
    v = json.load(open(sys.argv[1])).get("userns-remap") or ""
except Exception:
    v = ""
print("dockremap" if v == "default" else v.split(":")[0])
PY
)" || user=""
    [ -n "$user" ] || { echo 0; return; }
    line="$(grep -E "^${user}:" /etc/subuid 2>/dev/null | head -n1)" || true
    [ -n "$line" ] && echo "$line" | cut -d: -f2 || echo 0
}

base() {
    if have_docker; then running_base; else configured_base; fi
}

data_root() { docker info --format '{{.DockerRootDir}}' 2>/dev/null; }

# daemon.json lesen/aendern, ohne andere Einstellungen anzufassen.
daemon_set() {   # daemon_set on|off
    mkdir -p "$(dirname "$DAEMON_JSON")"
    [ -f "$DAEMON_JSON" ] && cp -p "$DAEMON_JSON" "$DAEMON_JSON.rimperio-bak"
    python3 - "$DAEMON_JSON" "$1" <<'PY'
import json, os, sys
path, mode = sys.argv[1], sys.argv[2]
try:
    data = json.load(open(path)) if os.path.exists(path) and os.path.getsize(path) else {}
except ValueError:
    sys.exit(f"{path} ist kein gueltiges JSON - bitte von Hand pruefen")
if mode == "on":
    data["userns-remap"] = "default"
else:
    data.pop("userns-remap", None)
tmp = path + ".rimperio-tmp"
with open(tmp, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
}

daemon_wants() {
    python3 - "$DAEMON_JSON" <<'PY' 2>/dev/null
import json, sys
try:
    print("on" if json.load(open(sys.argv[1])).get("userns-remap") else "off")
except Exception:
    print("off")
PY
}

# Der neu angelegte Unterordner <data-root>/<uid>.<gid> muss fuer das
# verschobene root erreichbar sein: alle Ordner darueber brauchen o+x.
open_parents() {
    local d="$1"
    while [ -n "$d" ] && [ "$d" != "/" ]; do
        [ -d "$d" ] && chmod o+x "$d"
        d="$(dirname "$d")"
    done
}

# 0 = Docker laeuft wieder, 1 = nicht (Aufrufer stellt zurueck).
restart_docker() {
    # RIMPERIO_DOCKER_RESTART: nur fuer Tests ohne systemd (eigener Befehl).
    if [ -n "${RIMPERIO_DOCKER_RESTART:-}" ]; then
        sh -c "$RIMPERIO_DOCKER_RESTART" || return 1
    else
        systemctl restart docker || return 1
    fi
    local i
    for i in $(seq 1 60); do
        docker info >/dev/null 2>&1 && return 0
        sleep 2
    done
    return 1
}

# ------------------------------------------------------------------ fix-perms
# Dateien auf dem Host, die Container lesen. Ohne Remapping (Versatz 0) sind
# es dieselben Besitzer wie bisher.
fix_perms() {
    local dir="$1" b app link f
    b="$(base)"; app=$((b + APP_UID)); link=$((b + LINK_UID))
    if [ -d "$dir/secrets" ]; then
        # root im Container (Kopie nach /run beim Start) und das Backend-Konto.
        chown "$b:$app" "$dir/secrets"; chmod 0710 "$dir/secrets"
        for f in "$dir"/secrets/*; do
            [ -f "$f" ] || continue
            chown "$b:$app" "$f"; chmod 0640 "$f"
        done
    fi
    if [ -f "$dir/data/portainer_password" ]; then
        chown "$b:$b" "$dir/data/portainer_password"; chmod 0600 "$dir/data/portainer_password"
    fi
    # Cluster (server/cluster/rimperio-cluster.sh legt an, hier nur Besitzer).
    if [ -d /etc/rimperio-cluster/pg ]; then
        chown -R "$b:$b" /etc/rimperio-cluster/pg; chmod 0700 /etc/rimperio-cluster/pg
    fi
    if [ -d /etc/rimperio-cluster/link ]; then
        chown -R "$link:$link" /etc/rimperio-cluster/link
    fi
    if [ -d /var/lib/rimperio-cluster/share/requests ]; then
        chown -R "$app:$app" /var/lib/rimperio-cluster/share/requests
    fi
    say "Besitzer angepasst (Versatz $b)."
}

# ------------------------------------------------------------------- Umstellen
compose_in() { (cd "$1" && shift && docker compose "$@"); }

project_name() {
    compose_in "$1" config --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])'
}

# Volumen umkopieren und Besitzer verschieben: delta = +Versatz (an) bzw.
# -Versatz (aus). Nur UIDs/GIDs im verschobenen Bereich werden angefasst.
shift_tree() {   # shift_tree <ordner> <delta> <versatz>
    python3 - "$@" <<'PY'
import os, sys
top, delta, base = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
def new(i):
    if delta > 0:
        return i + delta if i < 65536 else i
    return i + delta if base <= i < base + 65536 else i
for root, dirs, files in os.walk(top):
    for name in [root] + [os.path.join(root, n) for n in dirs + files]:
        st = os.lstat(name)
        u, g = new(st.st_uid), new(st.st_gid)
        if (u, g) != (st.st_uid, st.st_gid):
            os.lchown(name, u, g)
PY
}

migrate() {   # migrate on|off <dir> <yes>
    local want="$1" dir="$2" yes="$3"
    local cur proj work images vols v mp labels root_before need free i
    need_root
    have_docker || { echo "[userns] Docker laeuft nicht." >&2; exit 4; }
    [ -f "$dir/docker-compose.yml" ] || die "$dir ist keine RIMPERIO-Installation"
    cur="$(running_base)"
    if { [ "$want" = on ] && [ "$cur" != 0 ]; } || { [ "$want" = off ] && [ "$cur" = 0 ]; }; then
        say "Docker laeuft schon so ($( [ "$cur" = 0 ] && echo ohne Remapping || echo "Versatz $cur" ))."
        fix_perms "$dir"
        return 0
    fi
    proj="$(project_name "$dir")" || die "docker compose config in $dir schlaegt fehl"
    # Fremde Container waeren nach der Umstellung nicht mehr zu sehen (sie
    # bleiben im alten Datenordner liegen).
    local foreign
    foreign="$(docker ps -a --format '{{.Names}} {{.Label "com.docker.compose.project"}}' | awk -v p="$proj" '$2 != p {print $1}')"
    if [ -n "$foreign" ] && [ "$yes" != 1 ]; then
        die "Auf diesem Docker laufen auch andere Container ($(echo "$foreign" | tr '\n' ' ')). Sie waeren danach nicht mehr sichtbar. Mit -y trotzdem umstellen."
    fi
    if [ -d /etc/rimperio-cluster ] && [ "$yes" != 1 ]; then
        die "Cluster-Knoten: einen Knoten nach dem anderen umstellen und dazwischen 'rimperio-cluster status' pruefen. Mit -y fortfahren."
    fi
    root_before="$(data_root)"
    # Mit Remapping ist der Datenordner <data-root>/<uid>.<gid> - der
    # Arbeitsordner liegt in beiden Richtungen neben <data-root>.
    local plain_root="$root_before"
    [ "$cur" != 0 ] && plain_root="$(dirname "$root_before")"
    work="$(dirname "$plain_root")/rimperio-userns-work"
    mkdir -p "$work"; chmod 700 "$work"

    images="$(compose_in "$dir" config --images 2>/dev/null | sort -u | while read -r i; do
        docker image inspect "$i" >/dev/null 2>&1 && echo "$i"; done)"
    vols="$(docker volume ls -q --filter "label=com.docker.compose.project=$proj")"

    # Platz: Images (als Archiv) und Volumes (als Kopie) einmal zusaetzlich.
    # shellcheck disable=SC2086 # Liste bewusst getrennt
    need="$(docker image inspect --format '{{.Size}}' $images 2>/dev/null | awk '{s+=$1} END {print int(s/1024)}' || true)"
    need="${need:-0}"
    for v in $vols; do
        mp="$(docker volume inspect -f '{{.Mountpoint}}' "$v")"
        need=$(( need + $(du -sk "$mp" | cut -f1) ))
    done
    free="$(df -Pk "$work" | awk 'NR==2 {print $4}')"
    (( free > need + 1048576 )) || die "zu wenig Platz: gebraucht etwa $((need/1024)) MB + 1 GB Reserve, frei $((free/1024)) MB"

    say "Sichere Images ($(echo "$images" | wc -w)) ..."
    # shellcheck disable=SC2086 # Liste bewusst getrennt
    docker save -o "$work/images.tar" $images
    : > "$work/volumes.list"
    # Nur die alten Volumes DIESER Umstellung - eine fruehere Liste nennt nach
    # Hin und Zurueck womoeglich die heute benutzten Ordner.
    : > "$work/old-volumes.list"
    for v in $vols; do
        mp="$(docker volume inspect -f '{{.Mountpoint}}' "$v")"
        labels="$(docker volume inspect -f '{{range $k, $x := .Labels}}--label {{$k}}={{$x}} {{end}}' "$v")"
        # Optionen mitnehmen (etwa tmpfs fuer dbcreds) - sonst wuerde aus
        # einem Volume im Arbeitsspeicher eines auf Platte.
        opts="$(docker volume inspect -f '{{range $k, $x := .Options}}--opt {{$k}}={{$x}} {{end}}' "$v")"
        printf '%s\t%s\t%s\t%s\n' "$v" "$mp" "$labels" "$opts" >> "$work/volumes.list"
    done

    say "Halte RIMPERIO an ..."
    compose_in "$dir" down --remove-orphans

    say "Docker: userns-remap $want ..."
    daemon_set "$want"
    [ "$want" = on ] && open_parents "$plain_root"
    if ! restart_docker; then
        warn "Docker liess sich nicht neu starten - stelle zurueck."
        cp -p "$DAEMON_JSON.rimperio-bak" "$DAEMON_JSON" 2>/dev/null || daemon_set "$([ "$want" = on ] && echo off || echo on)"
        restart_docker || die "Docker startet nicht - 'journalctl -u docker' pruefen, $DAEMON_JSON von Hand richten."
        compose_in "$dir" up -d
        die "Umstellung abgebrochen, RIMPERIO laeuft wie vorher."
    fi
    local nb; nb="$(running_base)"
    if { [ "$want" = on ] && [ "$nb" = 0 ]; } || { [ "$want" = off ] && [ "$nb" != 0 ]; }; then
        warn "Docker hat die Einstellung nicht uebernommen - stelle zurueck."
        cp -p "$DAEMON_JSON.rimperio-bak" "$DAEMON_JSON" 2>/dev/null || daemon_set "$([ "$want" = on ] && echo off || echo on)"
        restart_docker || die "Docker startet nicht - 'journalctl -u docker' pruefen, $DAEMON_JSON von Hand richten."
        compose_in "$dir" up -d
        die "Umstellung abgebrochen, RIMPERIO laeuft wie vorher."
    fi
    local delta shiftbase
    if [ "$want" = on ]; then delta="$nb"; shiftbase="$nb"; else delta="-$cur"; shiftbase="$cur"; fi

    say "Lade Images ..."
    docker load -q -i "$work/images.tar" >/dev/null
    say "Uebernehme Volumes (Besitzer um $delta verschoben) ..."
    while IFS=$'\t' read -r v mp labels opts; do
        [ -n "$v" ] || continue
        # Ein Volume gleichen Namens auf dieser Seite ist ein alter Stand
        # (frueheres Hin und Her) - der aktuelle kommt von der anderen Seite.
        docker volume rm "$v" >/dev/null 2>&1 || true
        # shellcheck disable=SC2086 # Labels und Optionen bewusst getrennt
        docker volume create $labels $opts "$v" >/dev/null
        # Im Arbeitsspeicher: nichts zu kopieren (das Backend legt den Inhalt neu an).
        case " $opts " in *" --opt type=tmpfs "*) continue ;; esac
        local nm; nm="$(docker volume inspect -f '{{.Mountpoint}}' "$v")"
        cp -a --reflink=auto "$mp/." "$nm/"
        shift_tree "$nm" "$delta" "$shiftbase"
        echo "$v $mp" >> "$work/old-volumes.list"
    done < "$work/volumes.list"
    rm -f "$work/images.tar"

    fix_perms "$dir"
    {
        echo "date=$(date -Is)"
        echo "mode=$want"
        echo "base=$nb"
        echo "dir=$dir"
        echo "old_volumes=$work/old-volumes.list"
    } > "$MARK_FILE"

    say "Starte RIMPERIO ..."
    compose_in "$dir" up -d
    local cid st=""
    cid="$(compose_in "$dir" ps -q backend 2>/dev/null || true)"
    for i in $(seq 1 90); do
        st="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$cid" 2>/dev/null || true)"
        [ "$st" = healthy ] && break
        sleep 2
    done
    [ "$st" = healthy ] || die "Backend wird nicht gesund ('docker compose logs backend'). Rueckweg: $0 $([ "$want" = on ] && echo disable || echo enable) $dir -y"
    say "Fertig: Docker laeuft $([ "$want" = on ] && echo "mit Remapping (Versatz $nb)" || echo "ohne Remapping")."
    say "Die alten Volumes liegen noch im alten Datenordner (Rueckweg). Platz freigeben, wenn alles laeuft: $0 cleanup $dir"
}

cleanup() {   # cleanup <dir> <yes>
    local dir="$1" yes="$2" list v mp
    need_root
    [ -f "$MARK_FILE" ] || die "keine Umstellung vermerkt ($MARK_FILE fehlt)"
    list="$(sed -n 's/^old_volumes=//p' "$MARK_FILE")"
    [ -f "$list" ] || die "Liste der alten Volumes fehlt ($list)"
    [ "$yes" = 1 ] || die "Loescht die Volumes VOR der Umstellung (Rueckweg dann nur noch ueber eine Sicherung). Mit -y bestaetigen."
    while read -r v mp; do
        [ -n "$mp" ] || continue
        # Nie den Ordner, den Docker gerade fuer dieses Volume benutzt.
        if [ "$(docker volume inspect -f '{{.Mountpoint}}' "$v" 2>/dev/null)" = "$mp" ]; then
            warn "$v: $mp ist in Benutzung - bleibt."
            continue
        fi
        # Nur echte Volume-Ordner (…/volumes/<name>/_data) - nie etwas anderes.
        case "$mp" in */volumes/"$v"/_data) rm -rf -- "$(dirname "$mp")"; say "geloescht: $v (alt)";; esac
    done < "$list"
    rm -f "$list"
}

status() {
    local b
    b="$(base)"
    echo "daemon.json:   userns-remap $(daemon_wants)"
    if have_docker; then
        echo "Docker:        $( [ "$(running_base)" = 0 ] && echo "ohne Remapping (root im Container = root auf dem Host)" || echo "mit Remapping, Versatz $(running_base)")"
        echo "Datenordner:   $(data_root)"
    else
        echo "Docker:        laeuft nicht"
    fi
    echo "Versatz:       $b (Backend auf dem Host: UID $((b + APP_UID)))"
    [ -f "$MARK_FILE" ] && sed 's/^/Umstellung:    /' "$MARK_FILE"
    return 0
}

# Installer/ISO: nur bei leerem Docker einschalten - sonst verschwaende alles,
# was schon da ist, hinter dem neuen Datenordner.
fresh() {
    need_root
    if [ "$(daemon_wants)" = on ]; then
        if have_docker && [ "$(running_base)" = 0 ]; then
            restart_docker || die "Docker startet mit userns-remap nicht - 'journalctl -u docker' pruefen"
        fi
        say "userns-remap ist eingeschaltet (Versatz $(base))."
        return 0
    fi
    if have_docker; then
        if [ -n "$(docker ps -aq)" ] || [ -n "$(docker volume ls -q)" ]; then
            say "Docker ist nicht leer - nicht umgestellt. Spaeter: $0 enable <installationsordner>"
            exit 3
        fi
        open_parents "$(data_root)"
        daemon_set on
        if ! restart_docker; then
            daemon_set off
            restart_docker || true
            die "Docker startet mit userns-remap nicht - zurueckgestellt ('journalctl -u docker')"
        fi
    else
        daemon_set on
    fi
    say "userns-remap eingeschaltet (Versatz $(base))."
}

cmd="${1:-}"; shift || true
yes=0
args=()
for a in "$@"; do
    case "$a" in -y|--yes) yes=1 ;; *) args+=("$a") ;; esac
done
case "$cmd" in
    base) base ;;
    status) status ;;
    fresh) fresh ;;
    fix-perms) [ ${#args[@]} -eq 1 ] || exit 2; need_root; fix_perms "${args[0]}" ;;
    enable) [ ${#args[@]} -eq 1 ] || exit 2; migrate on "${args[0]}" "$yes" ;;
    disable) [ ${#args[@]} -eq 1 ] || exit 2; migrate off "${args[0]}" "$yes" ;;
    cleanup) [ ${#args[@]} -eq 1 ] || exit 2; cleanup "${args[0]}" "$yes" ;;
    *) sed -n '9,25p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
