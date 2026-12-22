#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# Datei:        scripts/security-check.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.04.00.00
# Beschreibung: Sicherheitsregeln der Compose-Dateien (CI-Job "security",
#               scripts/check.sh security). Liest die von docker compose
#               zusammengesetzte Konfiguration - Grundeinstellung mit jedem
#               Overlay und allen Zusatzdiensten - und prüft:
#                 * privileged und pid:host nur beim Einmal-Dienst
#                   hostd-bootstrap (Übergang, ohne Netz),
#                 * userns_mode:host (an userns-remap vorbei) nur dort und
#                   beim Socket Proxy,
#                 * den Docker-Socket nur beim Socket Proxy, und nur lesend,
#                 * keine Host-Ordner wie /, /etc, /proc, /var/lib/docker,
#                 * zusätzliche Fähigkeiten nur beim Backend (feste Liste),
#                 * das Backend: read_only, cap_drop ALL, no-new-privileges,
#                 * das Docker-Netz des Proxys: intern (ohne Ausgang),
#                 * OpenBao: read_only, cap_drop ALL, no-new-privileges,
#                   Port nur auf 127.0.0.1, im Netz "vault" nur mit
#                   Backend und PostgreSQL (im Cluster dazu der Tunnel
#                   cluster-peer ohne eigene Ports),
#                 * das Volume dbcreds (Datenbank-Konto des Syslog-
#                   Empfängers): tmpfs, nur bei Backend und Syslog (dort
#                   nur lesend).
#               Das Notfall-Overlay server/deploy/privileged.yml MUSS dabei
#               durchfallen - sonst prüft die Prüfung nichts.
#
#   Aufruf:  python3 scripts/security-check.py   (aus dem Repository)
# ---------------------------------------------------------------------------
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILES = ["portainer", "n8n", "openwebui", "postfix", "tugtainer", "watchtower"]
ENV = {
    "DB_PASSWORD": "pruef-db-passwort", "JWT_SECRET": "pruef-jwt-geheimnis",
    "N8N_PASSWORD": "pruef-n8n-passwort", "OPENWEBUI_SECRET_KEY": "pruef-openwebui-schluessel",
    "PORTAINER_ADMIN_PASSWORD": "pruef-portainer", "PUBLISH_IP": "192.0.2.10",
    "RIMPERIO_INSTALL_DIR": "/opt/rimperio",
}
OVERLAYS = [
    [],
    ["server/deploy/optional.yml"],
    ["server/deploy/optional.yml", "server/deploy/external-db.yml"],
    ["server/deploy/optional.yml", "server/deploy/hardened.yml"],
    ["server/deploy/cluster.yml"],
]

BOOTSTRAP = "hostd-bootstrap"
PROXY = "docker-proxy"
ALLOWED_CAPS = {
    "backend": {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID"},
    "syslog": {"NET_BIND_SERVICE"},              # Port 514
}
FORBIDDEN_SOURCES = ("/", "/etc", "/proc", "/sys", "/dev", "/boot", "/root", "/home",
                     "/var/lib/docker", "/var/run", "/run", "/usr", "/lib")
# Fest erlaubte Host-Pfade ausserhalb der Installation.
ALLOWED_HOST_BINDS = {
    "/run/rimperio-hostd",                       # Socket des Host-Helfers
    "/var/lib/rimperio-cluster/share",           # Cluster (rimperio-cluster)
    "/var/lib/rimperio-cluster/share/requests",
}
# Nur lesend erlaubt: Schluessel des Clusters (legt rimperio-cluster an).
ALLOWED_HOST_BINDS_RO = {
    "/etc/rimperio-cluster/pg",
    "/etc/rimperio-cluster/link",
}


def is_socket(path: str) -> bool:
    return path.rstrip("/").endswith("docker.sock") or path.rstrip("/") in ("/var/run/docker", "/run/docker")


def compose_config(workdir: str, files: list) -> dict:
    args = ["docker", "compose", "--env-file", os.path.join(workdir, "pruef.env")]
    for f in ["docker-compose.yml", *files]:
        args += ["-f", f]
    # external-db.yml schiebt den eingebauten PostgreSQL in ein Profil - fuer
    # die Pruefung bleibt er dabei (er soll ja ebenfalls den Regeln folgen).
    for p in PROFILES + ["unused-local-db"]:
        args += ["--profile", p]
    args += ["config", "--format", "json"]
    out = subprocess.run(args, cwd=workdir, capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"docker compose config ({' '.join(files) or 'Grundeinstellung'}): {out.stderr.strip()}")
    return json.loads(out.stdout)


def check(cfg: dict, workdir: str) -> list:
    problems = []
    services = cfg.get("services") or {}
    networks = cfg.get("networks") or {}
    for name, svc in sorted(services.items()):
        def bad(msg):
            problems.append(f"{name}: {msg}")

        if svc.get("privileged") and name != BOOTSTRAP:
            bad("privileged")
        for key in ("pid", "ipc", "userns_mode", "uts", "cgroup"):
            allowed = (name == BOOTSTRAP and key in ("pid", "userns_mode")) or \
                      (name == PROXY and key == "userns_mode")
            if str(svc.get(key) or "") == "host" and not allowed:
                bad(f"{key}: host")
        if str(svc.get("network_mode") or "") == "host":
            bad("network_mode: host")
        if svc.get("devices"):
            bad("devices")
        for opt in svc.get("security_opt") or []:
            if "unconfined" in str(opt):
                bad(f"security_opt {opt}")
        caps = set(svc.get("cap_add") or [])
        if not caps <= ALLOWED_CAPS.get(name, set()):
            bad(f"cap_add {sorted(caps)}")

        for vol in svc.get("volumes") or []:
            if vol.get("type") != "bind":
                continue
            source = os.path.normpath(vol.get("source") or "")
            if is_socket(source):
                if name != PROXY:
                    bad(f"Docker-Socket eingehängt ({source})")
                elif not vol.get("read_only"):
                    bad("Docker-Socket nicht nur lesend")
                continue
            inside = source == workdir or source.startswith(workdir + os.sep)
            if inside or source in ALLOWED_HOST_BINDS:
                continue
            if source in ALLOWED_HOST_BINDS_RO:
                if not vol.get("read_only"):
                    bad(f"{source} nur lesend erlaubt")
                continue
            if source in FORBIDDEN_SOURCES or any(source.startswith(p + "/") for p in FORBIDDEN_SOURCES[1:]):
                bad(f"Host-Ordner {source} eingehängt")
            else:
                bad(f"unbekannter Host-Pfad {source}")

    for name in ("backend", "syslog"):
        svc = services.get(name) or {}
        if not svc.get("read_only"):
            problems.append(f"{name}: read_only fehlt")
        if "ALL" not in (svc.get("cap_drop") or []):
            problems.append(f"{name}: cap_drop ALL fehlt")
        if not any("no-new-privileges" in str(o) for o in svc.get("security_opt") or []):
            problems.append(f"{name}: no-new-privileges fehlt")

    proxy = services.get(PROXY)
    if proxy is None:
        problems.append("docker-proxy fehlt")
    else:
        for net in (proxy.get("networks") or {}):
            if not (networks.get(net) or {}).get("internal"):
                problems.append(f"docker-proxy: Netz {net} ist nicht intern")
        if proxy.get("ports"):
            problems.append("docker-proxy: veröffentlichte Ports")

    bao = services.get("openbao")
    if bao is None:
        problems.append("openbao fehlt")
    else:
        if not bao.get("read_only"):
            problems.append("openbao: read_only fehlt")
        if "ALL" not in (bao.get("cap_drop") or []):
            problems.append("openbao: cap_drop ALL fehlt")
        if not any("no-new-privileges" in str(o) for o in bao.get("security_opt") or []):
            problems.append("openbao: no-new-privileges fehlt")
        for port in bao.get("ports") or []:
            if str(port.get("host_ip") or "") != "127.0.0.1":
                problems.append(f"openbao: Port {port.get('published')} nicht nur auf 127.0.0.1")
        if set(bao.get("networks") or {}) != {"vault"}:
            problems.append(f"openbao: Netze {sorted(bao.get('networks') or {})} statt nur vault")
        members = sorted(n for n, svc in services.items() if "vault" in (svc.get("networks") or {}))
        # Im Cluster (ab 0.57) kommt der Tunnel zum Partner dazu: er traegt den
        # Namen des Partner-OpenBao (Raft und Weiterleitung), leitet nur 8200
        # und 8201 an dessen 127.0.0.1 weiter und hat keine Ports nach aussen.
        allowed = ["backend", "openbao", "postgres"]
        peer = services.get("cluster-peer")
        if peer is not None and "vault" in (peer.get("networks") or {}):
            allowed = ["backend", "cluster-peer", "openbao", "postgres"]
            if peer.get("ports"):
                problems.append("cluster-peer: veröffentlichte Ports")
        if members != allowed:
            problems.append(f"Netz vault: {members} statt nur {', '.join(allowed)}")

    vol = (cfg.get("volumes") or {}).get("dbcreds")
    if vol is not None:
        if (vol.get("driver_opts") or {}).get("type") != "tmpfs":
            problems.append("Volume dbcreds: muss tmpfs sein (Datenbank-Konto nie auf Platte)")
        for name, svc in services.items():
            for v in svc.get("volumes") or []:
                if isinstance(v, dict) and v.get("source") == "dbcreds":
                    if name not in ("backend", "syslog"):
                        problems.append(f"{name}: darf das Volume dbcreds nicht einhängen")
                    elif name == "syslog" and not v.get("read_only"):
                        problems.append("syslog: dbcreds nur lesend")

    boot = services.get(BOOTSTRAP)
    if boot is not None:
        if boot.get("network_mode") != "none":
            problems.append(f"{BOOTSTRAP}: muss ohne Netz laufen (network_mode: none)")
        if str(boot.get("restart") or "no") != "no":
            problems.append(f"{BOOTSTRAP}: darf nicht neu starten")
        if boot.get("volumes") or boot.get("ports"):
            problems.append(f"{BOOTSTRAP}: keine Volumes/Ports")
    return problems


def main() -> int:
    if not shutil.which("docker"):
        print("docker fehlt - Prüfung nicht möglich")
        return 1
    failed = False
    with tempfile.TemporaryDirectory(prefix="rimperio-sec-") as tmp:
        work = os.path.join(tmp, "rimperio")
        os.makedirs(os.path.join(work, "data", "postfix"))
        open(os.path.join(work, "data", "postfix", "settings.env"), "w").close()
        shutil.copy(os.path.join(ROOT, "docker-compose.yml"), work)
        shutil.copytree(os.path.join(ROOT, "server", "deploy"), os.path.join(work, "server", "deploy"))
        with open(os.path.join(work, "pruef.env"), "w", encoding="utf-8") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in ENV.items())

        for files in OVERLAYS:
            label = " + ".join(files) or "Grundeinstellung"
            problems = check(compose_config(work, files), work)
            if problems:
                failed = True
                for p in problems:
                    print(f"::error title=Sicherheit ({label})::{p}")
            else:
                print(f"ok   {label}")

        # Gegenprobe: das Notfall-Overlay hebelt die Regeln aus und muss auffallen.
        problems = check(compose_config(work, ["server/deploy/privileged.yml"]), work)
        if any("backend: privileged" in p for p in problems):
            print("ok   Gegenprobe: privileged.yml wird erkannt")
        else:
            failed = True
            print("::error title=Sicherheit::Gegenprobe - privileged.yml fiel nicht auf, die Prüfung greift nicht")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
