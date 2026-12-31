# Changelog — Agents

Installer & Log-Forwarder für Linux/Windows (`agents/`). Versionsformat: [Semantic Versioning](README.md#versionsschema) ab `0.0.1`, davor `YYYY.MM.DD.HH.MM.SS`.

## 0.98.0 — Ausgabe schon während der Arbeit

### Added
- `internal/core/progress.go`: schickt die Ausgabe laufender Aufträge alle zwei Sekunden an `POST /api/rmm/agent/progress` – Befehle, Paket-Updates, Pi-hole, Docker-Updates (Schritte und geladene MB), Windows Update (gefundene Updates und Ergebnisse). Kennt der Server den Weg nicht, ruht das zehn Minuten.

## 0.79.0 — RAID: schnelle Meldung, Seriennummern

### Added
- **`internal/core/raid_watch.go`:** liest alle 10 s `/proc/mdstat` und checkt bei geändertem Zustand sofort ein (nach zwei gleichen Lesungen).
- **`internal/core/disk_linux.go`:** Modell und Seriennummer aus `/sys` und der udev-Datenbank, ohne die Platte anzusprechen. RAID-Bericht: `serial` je Platte, `total`/`missing` je mdadm-Verbund; Platte im Wiederaufbau aus `md/dev-*/state`.

### Changed
- Ein RAID-Bericht, der nicht ankam, geht mit dem nächsten Check-in erneut raus.
- `hw-report` und der Agent als root: kein `smartctl` für Platten am USB (`usb-skip`), stattdessen ein Hinweis.

### Fixed
- Ohne `/proc/mdstat` (md-Modul nicht geladen) gilt mdadm als gelesen: Ein verschwundener Verbund fällt so auf.
- Eine als defekt markierte Platte stand zusätzlich als „(fehlt)“ in der Liste.

## 0.77.0 — Pi-hole als Update

### Added
- `internal/core/pihole.go`, `pihole_linux.go`: Pi-hole (Core, FTL, Web) als ein Update `pi-hole` in `patch_scan` und `patch_apply`. Ob es geklappt hat, entscheiden die Versionen danach und der Dienst `pihole-FTL`, nicht der Exit-Code.
- Hilfsskript: Aufgaben `pihole-check` und `pihole-update`, ohne Angaben; nur, wenn `/usr/local/bin/pihole` root gehört und für andere nicht schreibbar ist.
- Test: `installer/linux/test-pihole.sh`.

## 0.75.0 — Container-Rückweg mit Daten

### Added
- **`internal/core/docker_backup.go`:** sichert vor `docker_update` alle beschreibbaren Mounts des angehaltenen Containers über einen Hilfscontainer und spielt sie zurück. Ablage `var/container-backups/<Container>/<Zeit>/`, altes Image unter `rimperio-rollback:…`.
- Auftrag `docker_release` (`backups`, `days`): Sicherungen freigeben; gelöscht wird beim nächsten `docker_scan` nach Ablauf. Ohne `managed` im Auftrag (Server vor 0.75.0) gibt der Agent sie nach 3 Tagen selbst frei.
- `docker_update`: Felder `backup_max_mb`, `no_backup_ok`, `managed`; Ergebnisse `needs_approval`, `unclear`, `restore_failed`; `backup` je Container.
- Tests: `docker_update_test.go` gegen einen echten Docker, jeder Fall über Compose und Docker-API.

### Changed
- `rollback` ist ohne Angabe vom Server aus.
- `waitHealthy` kennt gesund, kaputt und unklar.

### Fixed
- Bleibt der alte Container als `…-rimperio-old` liegen, startet ihn ein Neustart des Rechners nicht mehr.
- Das Zurückrollen legt das alte Image nicht mehr unter den Tag, wenn ein anderer Container schon mit dem neuen läuft.
- Compose erneuert den Container nicht (anderes Image in der Datei): Das gilt nicht mehr als Erfolg.

## 0.74.0 — QEMU-Gastagent für Proxmox

### Added
- Hilfsskript: Aufgabe `guest-agent [--linked]` installiert genau das Paket `qemu-guest-agent` (apt, dnf, yum), nur in einer QEMU/KVM-VM; ohne `--linked` nur, wenn der Kanal `org.qemu.guest_agent.0` da ist.
- Test: `installer/linux/test-guest-agent.sh` (Debian, Ubuntu, Rocky Linux).

## 0.73.0 — Sockets im Gesundheitsbild

### Added
- Linux: `sockets` im Gesundheitsbild (aktive systemd-Sockets).

## 0.67.0 — Kindersicherung am PC

### Added
- **`internal/family`:** Plan je Benutzerkonto, auch ohne Netz (`family.json` neben `agent.json`). Zählt aktive Minuten und Zeit je Programm, warnt, sperrt den Bildschirm, beendet gesperrte Programme. Windows über die Terminaldienste, Linux über systemd-logind.
- Hilfsskript: Aufgabe `family lock|end|kill|say`, nur für Konten von Personen (UID ab 1000), nie für das Dienstkonto.

### Changed
- Der Agent meldet sich vorzeitig, wenn sich beim Kind etwas ändert.

## 0.64.0 — Rauschfilter im Agent

### Added
- **`internal/core/lognoise.go`:** dieselben Regeln wie im Backend (`lognoise.json`, eingebettet). Der Agent lässt bekannte Routine weg, bevor er sie überträgt, und meldet die Anzahl je Regel beim Check-in (`log_noise`). Ohne Angabe vom Server (vor 0.64.0) filtert er nicht.
- Windows: Der Filter entscheidet am XML des Ereignisses, bevor Windows den Text formatiert – das ist der teure Teil.
- Tests: `lognoise_test.go`, `logs_windows_test.go` (echtes Ereignisprotokoll in der CI).

### Changed
- Linux: `journalctl` liefert nur die gebrauchten Felder (`--output-fields`), 300 Zeilen: 136 statt 327 KB.

### Fixed
- **`logship/install-windows.ps1`:** Fehlschläge im Sicherheitsprotokoll (falsches Passwort …) kommen als Warnung statt als Info.

## 0.63.3 — Tresor zurückspielen: Schlüsselwechsel zuverlässig

### Fixed
- `BaoRecoverySetup` (Einzelserver) wartet, bis OpenBao aktiv ist. Direkt nach dem Entsperren ist es kurz Standby, beantwortet `lookup-self` schon, vergisst beim Aktivwerden aber einen begonnenen Schlüsselwechsel.
- `bao.restore`: bis zu drei Versuche, wenn OpenBao den Wechsel ablehnt (nicht bei abgebrochener Verbindung). Die Meldung „nicht bestätigt“ nennt den Grund.
- Tests: `TestBaoRecoverySetupTiming`.

## 0.61.0 — Tresor aus der Sicherung, ISO mit TPM

### Added
- **`internal/hostd/bao_snapshot.go`:** `bao.snapshot` (Raft-Snapshot plus Token des Helfers in einer AES-GCM-Box, Schlüssel per HKDF-SHA256 aus dem Root-Schlüssel) und `bao.restore` (Teile prüfen, bevor etwas geändert wird; `snapshot-force`, alte Ablagen nach `.alt-<Zeit>`, OpenBao neu starten – erst dann gilt das zurückgespielte Schema –, entsperren, neu an den TPM binden, Datenbank-Engine neu einstellen, Zertifikat aus der zurückgespielten CA, neuer Wiederherstellungsschlüssel). Nur Einzelserver.
- **`internal/hostd/shamir.go`:** Teile zusammensetzen (GF(2⁸) wie OpenBao) – so öffnen die Teile des Wiederherstellungsschlüssels die Box ohne laufendes OpenBao.
- Kommandozeile: `bao-snapshot --out DATEI`, `bao-restore --bundle DATEI` (fragt die Teile ab, zeigt den neuen Schlüssel einmal).
- `install-hostd.sh`: Verweis `/usr/local/sbin/rimperio-hostd`, damit `sudo rimperio-hostd …` wie in der Doku geht.
- Anfragen an den Helfer bis 32 MiB (Snapshot im Rumpf).
- Tests: `shamir_test.go` (echte 3-von-5-Teile aus OpenBao), `testSnapshotRestoreReal` gegen zwei echte OpenBao (Fehlversuche ändern nichts, Daten zurück, alter Schlüssel gilt nicht mehr, neuer schon, Neustart entsperrt allein); `scripts/check.sh openbao` startet den zweiten Server.

### Fixed
- Compose: OpenBao bekommt ein `tmpfs` für `/tmp` – beim Zurückspielen eines Snapshots schreibt es ihn dorthin, sonst schlug das am schreibgeschützten Dateisystem fehl.

## 0.60.0 — Assistent für den Wiederherstellungsschlüssel

### Added
- **`bao.recovery.mark`** und `bao-recovery mark --id --place`: vermerkt den Ort eines Teils (`stored`), nur für Kennungen des aktuellen Schlüssels.
- **`bao-recovery assistant`**: geführt an der Konsole – Modell wählen, jeden Teil einzeln zeigen (QR mit `qrencode`, falls installiert), zur Kontrolle neu eingeben lassen, Ort vermerken, Bildschirm leeren.
- Fehler, bei denen nur noch der Wiederherstellungsschlüssel hilft (kein Teil, Teile passen nicht, nicht lesbar), nennen ihn ausdrücklich (`RecoveryHint`) – daran erkennt das Backend, dass es die Entsperr-Seite zeigen und melden soll; „OpenBao noch nicht erreichbar“ nicht.
- Tests: `TestBaoRecoveryMark`, `TestNeedsRecoveryHint`.

### Fixed
- **Update bestehender Server:** Beim Nachziehen einer neuen Einrichtungsstufe (etwa 4 → 5 mit 0.59) stellte der Helfer `rimperio/config` (`max_versions`) mit seinem eigenen Token ein – das darf er nicht (`permission denied`), die Anmeldung des Backends scheiterte. Das geschieht jetzt nur noch beim ersten Einrichten (mit Root). Test: `testUpgradeLevelReal` gegen echtes OpenBao.

## 0.59.0 — TPM-Entsperren und Wiederherstellungsschlüssel

### Added
- **`internal/hostd/bao_seal.go`:** Entsperr-Teile und Token liegen mit `systemd-creds` verschlüsselt (`openbao.cred` mit `host+tpm2`, ohne TPM `host`; `openbao-token.cred` mit dem Host-Schlüssel), `openbao.json` hält nur noch Angaben. Klappt das Verschlüsseln nicht, bleibt der Klartext (nie ausgesperrt, `store_error`). Einstellungen `BAO_SEAL` (`auto`/`tpm2`/`host`/`off`), `TPM2_DEVICE`, `BAO_TPM_PCRS`. Jedes Entsperren wird festgehalten (`unseal.json`).
- **`internal/hostd/bao_recovery.go`:** Wiederherstellungsschlüssel 1, 2 von 3 oder 3 von 5 über `sys/rotate/root` mit Prüfschritt (neue Host-Teile liegen verschlüsselt bereit, bevor sie gelten; Abbruch dazwischen sperrt nicht aus). Entsperren damit prüft Kennungen vorab, gibt den Fortschritt zurück und bindet die Teile des Hosts danach neu.
- **Kommandos:** `bao-unseal [--boot --wait N]` (Konsole ohne Echo oder stdin), `bao-recovery setup --scheme X [--json] | status`, `bao-seal status | bind [--pcrs 7|none]`.
- **Aktionen:** `bao.unseal` (auch vor mTLS) und `bao.recovery`, beide privilegiert.
- **install-hostd.sh:** Unit `rimperio-openbao-unseal.service`, `systemd-creds setup`, Zugriff auf `/dev/tpmrm0` (`DeviceAllow`), Umzug alter Installationen per `bao-seal bind`; beim Entfernen bleiben Angaben und `.cred` unter `/root/rimperio-openbao-<Zeit>/`.
- **Cluster:** Wiederherstellungsschlüssel nur auf dem führenden Knoten; `key-import` behält die eigene Ablage und schiebt alte Teile beiseite; `rimperio-cluster` holt die Teile alle 15 Minuten (`bao_key_refresh`).
- Richtlinie des Helfers um `sys/rotate/root/*` erweitert (`BaoSetupLevel` 5).
- Tests: `bao_seal_test.go` (nachgebautes `systemd-creds`, echter swtpm als root), Wiederherstellung im echten OpenBao (`TestBaoRealServer`: 1 Teil reicht nicht, fremder Teil, TPM-Ausfall, Neubinden, Abbruch mittendrin, alle Modelle), Verbundtest (Standby, Abgleich, Entsperren per stdin); CI-Teil `scripts/check.sh tpm`.

## 0.58.0 — Kurzlebige Datenbank-Konten im Cluster

### Added
- **`bao-setup --cluster`:** im Cluster stellt der Helfer die Datenbank nur damit um (ruft `rimperio-cluster`) und nur, wenn hier die Datenbank Primary ist, OpenBao als einziger Wähler führt und der Partner als Nicht-Wähler folgt (`clusterDBReason`). Ohne `--cluster` (Update-Skript) bleibt es im Cluster beim Passwort – mitten im rollierenden Update wäre der Partner noch alt.
- `bao-cluster status` meldet `peer_follows`.
- Tests: `TestClusterDBReason`; der Verbundtest prüft `peer_follows` und dass `bao-setup` ohne `--cluster` im Cluster nicht umstellt.

## 0.57.0 — OpenBao im Cluster

### Added
- **`internal/hostd/bao_cluster.go`, Kommando `rimperio-hostd bao-cluster`** (nur root, für `rimperio-cluster`): `status [--kv]`, `set <ich> <partner>`, `unset`, `lead [--force] [--drop-peer]` (einziger Wähler; nach einem Ausfall per `raft/peers.json`), `follow` (eigene Daten beiseite, Beitritt, dauerhaft Nicht-Wähler), `handover` (Partner zum Wähler, Rücktritt, sich selbst herabstufen), `seal`, `key-export`/`key-import`. Markierung `openbao-cluster.json` neben `openbao.json`.
- **Entsperr-Sperre:** im Cluster entsperrt der Helfer nur passend zur Rolle der Datenbank (`CLUSTER_ROLE_FILE`, Vorgabe `/var/lib/rimperio-cluster/share/pg-role`): Leader nur als Primary, Nicht-Wähler als Primary oder Standby. Ein zurückkehrender alter Leader bleibt versiegelt. Ein Nicht-Wähler richtet weder Engines noch PKI ein.
- Richtlinie des Helfers um `sys/step-down` und `sys/seal` erweitert (`BaoSetupLevel` 4).
- Tests: `bao_cluster_test.go` (Sperre, Verbund-Prüfungen, Markierung, Schlüssel), `server/cluster/tests/test-openbao-cluster.sh` (zwei echte OpenBao und der echte Helfer: Beitritt, Ausfall beider Seiten, Übernahme, Sperre, Rückkehr, Wechsel, Auflösen; in CI und `scripts/check.sh cluster`).

### Changed
- Knoten-ID und Adressen von OpenBao kommen aus der Umgebung (`BAO_RAFT_NODE_ID`, `BAO_API_ADDR`, `BAO_CLUSTER_ADDR`), nicht mehr aus `rimperio.hcl`. Ein Einzelserver bleibt `rimperio-1` unter `openbao`.

## 0.55.0 — SSH-Härtung über das Hilfsskript

### Added
- **`rimperio-helper ssh-harden`** (install-agent.sh): `status` (wirksame Werte aus `sshd -T`, Konten mit Schlüssel, CA, Rückfall), `apply strict|keys [--ca BASE64] [--confirm]` (Datei `sshd_config.d/09-rimperio-agent.conf`, optional `TrustedUserCAKeys` → `/etc/ssh/rimperio_agent_ca.pub`; vorher `sshd -t` und Prüfung, ob die Datei wirkt; danach Probe, welche Anmeldungen sshd anbietet; bei Fehler sofort zurück), `confirm`, `revert` und `rollback` (Zeitgeber `rimperio-ssh-rollback`, 10 Minuten). Lehnt ab: kein Konto mit Schlüssel ohne `--confirm`, fehlendes `Include`, fremde `TrustedUserCAKeys`, andere Datei gewinnt, RIMPERIO-Server selbst (`10-rimperio.conf`), CA kein Ed25519.
- **Hilfsskript im Programm:** `installer/linux` bettet install-agent.sh ein (`go:embed`), `rimperio-agent helper-script [-user] [-release]` gibt das Hilfsskript aus (Kopfwerte streng geprüft). `agent-update` erneuert damit das Hilfsskript aus dem geprüften neuen Programm (`bash -n`, root 0755, Tausch per `mv`).
- sshd per `ssh.socket` (Ubuntu ab 22.10): fehlt `/run/sshd`, legt das Hilfsskript es vor `sshd -t` an; Neuladen ist dort nicht nötig. Der Rückfall-Zeitgeber läuft mit `--collect` und 10 s Genauigkeit und stoppt sich beim Zurücknehmen nicht selbst.
- Tests: `installer/linux/helper_test.go`, `installer/linux/test-ssh-harden.sh` (echter sshd im Container: Schlüssel und Zertifikat gehen, Passwort nicht, Rückfall, Ablehnungen; dazu ein systemd-Container mit `ssh.socket`, in dem der Zeitgeber wirklich zurücknimmt; in CI und `scripts/check.sh`).

## 0.54.0 — mTLS zum Host-Helfer, SSH-CA in OpenBao

### Added
- **`internal/hostd/bao_pki.go`:** PKI in OpenBao (`pki/`, Wurzel „RIMPERIO intern“, Rollen `rimperio-backend` nur Client 24 h und `rimperio-hostd` nur Server 30 Tage, `no_store`) und SSH-CA des Terminals (`ssh/`, Ed25519, Rolle `terminal`: nur Principal `rimperio-terminal`, höchstens 10 min, nur `permit-pty`/`source-address`). `BaoSetupLevel` 3.
- **mTLS am Socket:** derselbe Socket spricht TLS 1.3 (erstes Byte 0x16) und für ältere Backends HTTP. Client-Zertifikat (unsere CA, CN `rimperio-backend`, Verwendung Client) plus erlaubte UID. Nach dem ersten Zertifikat gilt das Token nicht mehr (`tls/enforced`, Kopie in `secrets/` gelöscht); ohne Zertifikat nur `ping`, `bao.status`, `bao.login`.
- Server-Zertifikat unter `/etc/rimperio-hostd/tls/` (root:rimperio-ops 0640), wird bei Änderung neu geladen und zehn Tage vor Ablauf erneuert (interne Aktionen `tls.enforce`, `tls.renew`).
- Kommandozeile `mtls-reset` (Token wieder annehmen, Kopie neu anlegen) – das Wartungsskript ruft es, wenn ein Rückfall einen Stand vor 0.54 zurückspielt.
- Tests: `server_tls_test.go` (echter Socket: Token vorher, Zertifikat, fremde CA, falscher Name, Server-Zertifikat als Client, Bootstrap, UID, Rückfall, Erneuerung); `TestBaoRealServer` prüft PKI und SSH-Rolle gegen ein echtes OpenBao.

### Changed
- `terminal.cert` lässt in OpenBao unterschreiben, sobald `TrustedUserCAKeys` deren Schlüssel nennt; `bao-setup`/`ssh-setup` stellen um und löschen den alten CA-Schlüssel. Ohne OpenBao wie bisher.
- `install-hostd.sh` legt keine Token-Kopie mehr an, solange mTLS gilt.
- `bao.status` meldet `pki`, `ssh_ca` und `mtls` (bereit, erzwungen, Ablauf des Server-Zertifikats).

## 0.53.0 — Datenbank-Konten aus OpenBao

### Added
- **`internal/hostd/bao_db.go`:** Datenbank-Engine in OpenBao (`database/`, Verbindung `rimperio`, Admin-Konto `rimperio_bao` mit von OpenBao neu gesetztem Passwort, Rollen `backend` und `syslog`). Umstellung mit Nachweis: erst wenn sich das Backend mit einem Konto aus OpenBao anmeldet, verliert `rimperio` sein Passwort und `DB_PASSWORD`/`JWT_SECRET` verschwinden aus der `.env` – sonst alles zurück. Nicht bei externer Datenbank, Cluster oder `RIMPERIO_DB_DYNAMIC=off`.
- Aktion `bao.db` (Umstellung als eigene Unit); Kommandozeile `bao-setup [--no-db]`, `db-static` (zurück zum festen Passwort).
- Tests in `bao_db_test.go`.

### Changed
- Richtlinien: Backend darf `database/creds/backend|syslog` lesen und Leases verlängern/widerrufen; der Helfer verwaltet die Engine, bekommt selbst aber keine Konten.
- Dateien, die der Helfer ersetzt (etwa die `.env`), behalten ihren Besitzer – vorher gehörten sie danach root.
- `install-hostd.sh` ruft `bao-setup --no-db` (die Datenbank stellen install.sh bzw. das Update nach dem Start um).

## 0.52.0 — OpenBao über den Host-Helfer

### Added
- **`internal/hostd/bao.go`:** OpenBao einrichten (initialisieren, entsperren, KV `rimperio/`, AppRole `backend`, Richtlinien `rimperio-backend`/`rimperio-hostd`), Root-Token widerrufen; Schlüssel und Helfer-Token in `/etc/rimperio-hostd/openbao.json` (root 0600). Aktionen `bao.status` (nie Geheimnisse) und `bao.login` (eingepackte, einmal nutzbare Secret-ID, 2 Minuten). Der Helfer selbst darf keine Geheimnisse lesen.
- Kommandozeile: `rimperio-hostd bao-setup`, `bao-status`.
- Tests in `bao_test.go` (Attrappe und echtes OpenBao).

### Changed
- `hostd.conf`: `BAO_ADDR` (nur 127.0.0.1). `install-hostd.sh` richtet OpenBao ein und sichert `openbao.json` beim Entfernen nach `/root`.

## 0.50.0 — Terminal über SSH

### Added
- **`internal/hostd/terminal.go`:** Terminal-Konto (`TERMINAL_USER` in `hostd.conf`, mit Prüfung gegen root-gleiche Konten), SSH-Zertifizierungsstelle (root 0600), sshd-Drop-in (`TrustedUserCAKeys`, `AuthorizedPrincipalsFile`), Aktionen `terminal.status`, `terminal.cert` (3 Minuten, Principal `rimperio-terminal`, `-O clear -O permit-pty`, `source-address` der Docker-Netze), `terminal.harden` (Drop-in `09-rimperio-hardening.conf`, `sshd -t`, Rückfall), `totp.setup|confirm|disable` (pam_oath nur für das Terminal-Konto, RFC 6238).
- Kommandozeile: `rimperio-hostd ssh-setup`, `terminal-user <konto>`, `ssh-keys`.
- Tests in `terminal_test.go` (echtes `ssh-keygen`, RFC-6238-Vektoren, PAM-Zeilen, Kontoprüfung).

### Changed
- **`hostd/install-hostd.sh`:** behält bzw. findet das Terminal-Konto (`--terminal-user`), richtet SSH ein; die Unit darf `sshd_config.d`, `pam.d` und den Einstellungsordner schreiben (nur der root-Teil kann es).

## 0.47.0 — Host-Helfer mit userns-remap

### Changed
- **`internal/hostd`:** erlaubt neben den Konten aus `ALLOWED_UIDS` auch deren verschobene Gegenstücke (`<Basis>+uid`, nie für root); Basis aus `/etc/docker/daemon.json` (`userns-remap`) und `/etc/subuid`. `secret.write` gibt `portainer_password` der Basis.
- **`hostd/install-hostd.sh`:** Ordner `secrets/` und Token gehören `<Basis>:<Basis>+10020`, wenn `userns-remap` aktiv ist.

## 0.46.0 — Host-Helfer rimperio-hostd

### Added
- **`cmd/rimperio-hostd`, `internal/hostd`:** Host-Helfer für den RIMPERIO-Server. HTTP über Unix-Socket (`POST /v1/call`, `GET /v1/health`), Token + Konten-Liste (`SO_PEERCRED`), feste Aktionsliste mit erlaubten Parametern und Prüfungen; root-Teil (`rimperio-hostd privileged`, über sudo) prüft erneut und liest nur `/etc/rimperio-hostd/hostd.conf`; interne Aktionen (`reboot.priv`) nicht über den Socket erreichbar. Lange Aufgaben über `systemd-run`.
- **Prüfung der Compose-Anpassungen:** Vergleich der zusammengesetzten Konfiguration mit und ohne Anpassung über alle Profile, ohne Interpolation; gesperrte Felder, Host-Ordner nur unter `data/` (Symlinks aufgelöst), benannte Volumes nur deklariert.
- **`hostd/install-hostd.sh`:** Konto `rimperio-ops`, Programm, Einstellungen, Token, sudoers (ein Befehl), polkit-Regel (Neustart), gehärtete systemd-Unit; `--uninstall`. Eine Installation je Server (Rückgabe 3 für eine zweite).
- **`hostd/install-from-image.sh`, `hostd/Dockerfile`, `hostd/bootstrap.sh`:** Programm aus dem Image `rimperio/hostd:local`; Einmal-Dienst `hostd-bootstrap` für den Umstieg älterer Installationen.
- Tests: `internal/hostd` (Aktionen, Parameter, `.env`-Regeln, Override-Regeln, echte `docker compose`-Prüfung, Server/Token).

## 0.43.1 — Port der FRITZ!Box-Oberfläche

### Changed
- **`install.sh`:** neuer Wert `FRITZWEB_PORT` in der `.env` (erster freier ab 8444, auch bei Updates nachgetragen); bei aktiver ufw-Freigabe für HTTPS wird der Port mit freigegeben.
- **`rimperio-cluster.sh`:** HAProxy nimmt `FRITZWEB_PORT` auf der VIP an und reicht ihn mit PROXY-Protokoll an die Knoten (`deploy/cluster.yml` veröffentlicht ihn auf `PUBLISH_IP`).
- **Appliance:** ufw gibt 8444/tcp frei.

## 0.37.1 — Keine Geräteübernahme über den Namen

### Changed
- **`logship/install-linux.sh`, `install-windows.ps1`:** Antwortet die Anmeldung mit 409 (Gerät gleichen Namens, Anmeldung von anderer Adresse), bricht der Installer mit Hinweis ab, statt mit der Einladung weiterzulaufen (die keine Logs liefern darf).

## 0.36.0 — Hyper-V überwachen

### Added
- **`internal/core/hyperv.go`, `hyperv_windows.go`:** Auf Hyper-V-Hosts (erkannt an `vmms.exe`) alle 5 Minuten ein Bericht im Check-in (`hypervisor`): Host (Hypervisor-CPU, RAM, Laufzeit, Version), Failover-Cluster-Knoten, alle VMs (Zustand, CPU, RAM inkl. Bedarf/dynamisch, Takt-Signal, Integrationsdienste, Replikation, Prüfpunkte, VHDs, Netzwerkadapter mit IPs), Volumes und CSV (mit „hier liegen VM-Dateien“), virtuelle Switches, Fehler der Hyper-V-Protokolle (24 h). PowerShell als `-EncodedCommand`, Ausgabe UTF-8; erhoben im Hintergrund, der Check-in wartet nie darauf.
- Tests: `hyperv_test.go`.

## 0.29.0 — Cluster: beide Knoten kennen

### Added
- **`internal/core/cluster.go`:** Knotenliste aus dem Check-in (`cluster.nodes`, höchstens zwei, geprüft) wird in `agent.json` (`cluster_nodes`) gespeichert. Antwortet die Cluster-Adresse nicht (nur Transportfehler, kein HTTP-Fehler), probiert der Agent die Knoten der Reihe nach – mit ursprünglichem `Host` und TLS-Servernamen – und bleibt 5 Minuten bei der Adresse, die geantwortet hat.
- Tests: `cluster_test.go`.

### Fixed
- **`client.go`:** `SendRelayResults`/`Goodbye` kopierten den Client samt Mutex (`go vet`) – jetzt `withTimeout()`.
## 0.28.0 — Sicherheitsprüfungen und Paketquellen

### Added
- **`security.go`/`security_linux.go`:** Prüfungen (`security.checks` in den Specs): SSH, Firewall, Neustart, UID 0;
  Windows in `specs_windows.go` (SMBv1, RDP/NLA, UAC, Auto-Anmeldung, Gastkonto, Virenschutz, Firewall,
  Windows Update, Neustart, BitLocker, Secure Boot).
- **Software (Linux):** Quellpaket und Quellversion (dpkg) bzw. volle Version und Quell-RPM (rpm) für den
  Schwachstellen-Abgleich; nur installierte Pakete (`ii`/`hi`).
- **Tests:** `security_test.go`.

## 0.27.0 — Specs und Hardware-Zustand

### Added
- **`specs.go`:** Datentypen `Specs`, `HwHealth`, `HwEvent`; Auswertung von dmidecode (`ApplyDmidecode`), smartctl-JSON
  (`ParseSmartctl`, ATA/NVMe/SCSI), Kernel-Log (`ClassifyKernelLog`: EDAC, MCE, I/O-Fehler, SATA/NVMe, Firmware,
  PCIe), Windows-Platten (`ParseWinDisks`), Bewertung der Platten (`RateDisk`), Erkennung virtueller Maschinen.
  Specs in der Inventur (`specs`), Zustand alle 15 min im Check-in (`hwhealth`).
- **`specs_linux.go`:** `/sys/class/dmi/id`, dmidecode und SMART über `sudo -n rimperio-helper hw-report` (als root
  direkt), `/sys/block` als Rückfall, EDAC-Zähler, `journalctl -k`, lspci, Netzwerkkarten, TPM, Secure Boot, LUKS.
- **`specs_windows.go`:** CIM/PowerShell für Specs, `Get-PhysicalDisk` mit Zuverlässigkeitszählern und
  SMART-Vorhersage, WHEA-Logger, Speicherdiagnose, BugCheck/Kernel-Power, Geräte mit Fehlercode, Plattenereignisse.
- **Tests:** `specs_test.go`.

## 0.25.0 — RAID-Zustand

### Added
- **`raid.go`:** Datentypen, Auswertung (`ParseMdstat`, `ParseZpoolStatus`, `ParseStorcli` für storcli/perccli,
  `ParseMegacli`, `ParseSsacli`, `ParseArcconf`, `ParseOmreport`, `ParseDiskpartVolumes` englisch/deutsch,
  `ParseStorageSpaces`), Zuordnung Controller → Werkzeug, Takt: Bericht alle 5 min im Check-in (`DueRaid`),
  root-Werkzeuge höchstens alle 15 min.
- **`raid_linux.go`:** `/proc/mdstat`, `zpool status`, Btrfs über `/sys/fs/btrfs` (fehlende Platten, `error_stats`),
  RAID-Controller über die gebundenen PCI-Treiber; Hersteller-Werkzeuge direkt (root) oder über
  `sudo -n rimperio-helper storage-report`, verständliche Hinweise, wenn das Hilfsskript fehlt oder zu alt ist.
- **`raid_windows.go`:** Speicherplätze per PowerShell (`Get-VirtualDisk`, `Get-PhysicalDisk`, `Get-StorageJob`,
  `Win32_SCSIController`), `diskpart list volume` nur bei dynamischen Datenträgern, Hersteller-Werkzeuge an den
  üblichen Orten.
- **`install-agent.sh`:** Hilfsskript-Aufgaben `storage-report` (RAID) und `hw-report` (dmidecode, SMART), beide nur
  lesend und ohne Journal-Eintrag je Aufruf.
- **Tests:** `raid_test.go`.

## 0.24.3 — Windows: gesperrte agent.json

### Fixed
- **`config.go` / `config_windows.go`:** `PrepareConfig` legt das Verzeichnis an, setzt die Rechte und prüft ohne Änderung, ob `agent.json` beschreibbar ist. Bei „Zugriff verweigert“ auf eine vorhandene Datei: `takeown /f … /a`, `icacls … /reset`, Schreibschutz weg, erneute Prüfung. Meldung mit Hinweis auf Adminrechte bzw. Virenschutz.
- **`EnrollAndSave`** (`setup`, `enroll`): ruft `PrepareConfig` vor der Anmeldung – scheitert das Schreiben, bleibt der Server unberührt und die Einladung gültig.
- **Tests:** `config_test.go`.

## 0.24.2 — Linux-Installer: erster Check-in, Selbst-Deinstallation, getcwd

### Fixed
- **`install-agent.sh`:** wartet nach dem Start bis zu 20 s auf „Erster Check-in ok“ (ältere Agents: 5 s). Führt der Agent dabei eine noch eingereihte Deinstallation aus („Deinstallation vom Server angefordert“ im Journal oder Programm weg), bricht der Installer mit genau diesem Grund ab statt mit „Der Dienst startet nicht“. Läuft der Dienst nicht, stehen die Journal-Zeilen seit dem Start in der Ausgabe; „Check-in fehlgeschlagen“ ist nur ein Hinweis.
- **`install-agent.sh`:** `cd /` gleich am Anfang (relatives `--binary` wird vorher aufgelöst) – kein „getcwd“ je Unterbefehl, wenn das Arbeitsverzeichnis gelöscht ist. Übersicht: `sudo journalctl -u rimperio-agent -f`.

### Added
- **Agent:** Logzeile „Erster Check-in ok — mit dem Server verbunden.“ nach dem ersten Check-in samt Befehlen. `rimperio-agent uninstall` weist auf `cd /` hin, wenn die Shell im gelöschten Installationsordner stand.

## 0.23.0 — Geschwindigkeitstest (Provider-Check)

### Added
- **`internal/core/speedtest.go`:** Ping (Median, Schwankung), Download und Upload gegen einen Dienst mit der Schnittstelle von `speed.cloudflare.com` (`/__down?bytes=N`, `/__up`). Je Strom eine eigene HTTP/1.1-Verbindung, Paketgröße passt sich an, Anlaufzeit zählt nicht, Upload zählt nur Bestätigtes. Nur HTTPS, höchstens 30 s je Richtung und 8 Verbindungen, ein Test zur Zeit. Liefert auch lokale Adresse und Standort des Testservers.
- Auftrag über die Warte-Verbindung (`RelayRequest.kind = "speedtest"`), eigene Sperre statt der Plätze der Weiterleitung. Fähigkeit `speedtest`, abschaltbar mit `"speedtest": "off"` in `agent.json` bzw. `RIMPERIO_SPEEDTEST=off`.
- **Tests:** `speedtest_test.go`.

### Changed
- `Capabilities`: `relay` und `speedtest` getrennt – `relay=off` schaltet den Test nicht mit ab.

## 0.18.0 — Agent-Update

### Added
- **`install-agent.sh` / Hilfsskript:** Aufgabe `agent-update VERSION` – Programm der Version aus dem Release laden (`RELEASE_BASE` aus der Installation, `latest` wird zur festen Version), `.sha256` ist Pflicht, die Datei muss sich mit genau dieser Version melden, Austausch per `mv`, Neustart über eine kurzlebige `systemd-run`-Unit. Vom Server angestoßen (`app/agentupdate.py`).

## 0.14.0 — Windows: Tray-Programm, Startmenü, Logo überall

### Added
- **Tray-Programm** (`cmd/rimperio-tray`, nur Windows, `fyne.io/systray`, ohne CGO, `-H windowsgui`): RIMPERIO-Logo im Infobereich; Menü mit Dienst-Zustand (über `OpenSCManager`/`SERVICE_QUERY_STATUS`, ohne Adminrechte), Server, letzter Meldung, *Weboberfläche öffnen* (nur http/https), *Dienst neu starten* (`rimperio-agent.exe restart` per `runas`), *Info*, *Symbol ausblenden*. Eine Instanz je Sitzung (Mutex `Local\RIMPERIO-Tray`), beendet sich in Sitzung 0. Manifest: `asInvoker`, PerMonitorV2.
- **Status für das Tray** (`internal/status`): Der Dienst schreibt nach jedem Check-in Zustand (`ok`/`error`/`enrolling`/`stopped`), letzte Meldung, letzten Fehler, Server, Agent-ID, Standort und Version nach `HKLM\SOFTWARE\RIMPERIO\Agent\Status` – lesbar für Benutzer, ohne Token. `cleanup` und `uninstall` löschen den Schlüssel.
- **MSI** (`rimperio-agent.wxs`): `rimperio-tray.exe`, Startmenü-Verknüpfung *RIMPERIO Agent* mit Logo, Autostart `HKLM\…\Run`, Start nach der Installation (`LaunchTray`), Beenden in allen Sitzungen vor Update/Deinstallation (`CloseTray`, `taskkill` als SYSTEM); „Apps & Features“ mit `ARPHELPLINK`, `ARPURLUPDATEINFO`, `ARPCOMMENTS`, `ARPCONTACT`, `ARPINSTALLLOCATION`.
- **CI** (`msi`-Job): prüft Tray-Datei, Startmenü-Eintrag, Autostart, Eintrag unter „Apps & Features“ mit Symbol und Installationsordner, Status-Schlüssel sowie das Entfernen von allem.

### Fixed
- **MSI als 64-Bit-Paket** (`build-msi.ps1`: `wix build -arch x64`): Ohne den Schalter baute WiX ein x86-Paket, `ProgramFiles64Folder` zeigte auf `C:\Program Files (x86)`. Ein Update ersetzt das alte Paket (gleicher UpgradeCode) und zieht den Dienst nach `C:\Program Files\RIMPERIO Agent` um. Die CI-Probe „Programm entfernt“ prüfte dadurch bisher den falschen Ordner.

### Changed
- **Logo** nach `internal/brand/rimperio.ico` (vorher `installer/windows/rimperio.ico`), jetzt mit 16, 20, 24, 32, 40, 48, 64 und 256 px; `docs/brand/make-ico.mjs` rechnet die Größen selbst (ohne Abhängigkeiten).
- `build-agent.ps1` baut `rimperio-agent.exe` und `rimperio-tray.exe` (beide mit Versions-Ressource und Logo), `build-msi.ps1` packt und signiert beide; das Release hängt `rimperio-tray.exe` mit an, die SignPath-Konfiguration `agent-exe` signiert beide.
- `install-agent.ps1`: lädt zusätzlich `rimperio-tray.exe` (gegen `rimperio-tray.exe.sha256` geprüft, gleiche Funktion wie für den Agent), legt Startmenü-Eintrag und Autostart an (`-NoTray`, `-TrayUrl`); `rimperio-agent uninstall` (ohne MSI) beendet das Tray und entfernt beides wieder.

## 0.12.0 — Abmeldung vor dem Ausschalten

### Added
- **Goodbye** (`internal/core/client.go`, `runner.go`): vor dem Herunterfahren (Windows-Dienst: `Shutdown`), beim Dienst-Stopp (`stop`) und beim Einschlafen (`sleep`) ein kurzer POST an `/api/rmm/agent/goodbye` (3 s Zeitgrenze, Fehler werden nur protokolliert).
- **Energieereignisse unter Windows** (`power_windows.go`): `PowerRegisterSuspendResumeNotification` (powrprof.dll) – erfasst Ruhezustand, Energiesparen und das Herunterfahren mit Schnellstart, bei dem Dienste kein Shutdown bekommen. Nach dem Aufwachen checkt der Agent sofort ein; zwischen Abmeldung und Einschlafen keine Check-ins mehr.

## 0.11.1 — Aufträge können den Agent nicht mehr blockieren

### Fixed
- **Hängender Auftrag blockierte den Agent** (`internal/core/exec.go`): Startete ein Skript ein Programm, das weiterlief und die geerbte Ausgabe offen hielt (z. B. `tvnserver -controlservice` mit einem Meldungsfenster, das als SYSTEM niemand sieht), wartete `Execute` darauf – auch nach dem Zeitlimit, notfalls ewig. Jetzt höchstens 10 s (`cmd.WaitDelay`); ist die Shell sauber fertig, gilt das Ergebnis mit Hinweis in stderr.
- **Zeitlimit unter Windows** (`exec_windows.go`): beendet den ganzen Prozessbaum (`taskkill /T /F`), nicht nur die Shell – gestartete Programme bleiben nicht liegen.
- **Tests:** `exec_unix_test.go` (Kindprozess hält die Ausgabe offen, Zeitlimit mit Kindprozess, Exitcode).

## 0.11.0 — Prüfsummen beim Installieren

### Security
- **Release mit Prüfsummen** (`.github/workflows/agent-release.yml`): zu jedem Linux-Programm, zu `rimperio-agent.exe` und `rimperio-agent.msi` liegt `<datei>.sha256` im Release (Windows nach dem Signieren erzeugt).
- **`installer/linux/install-agent.sh`:** prüft den Download gegen `<url>.sha256`, **bevor** das Programm als root zum ersten Mal startet (`version`-Abfrage). Passt sie nicht: Abbruch, Datei gelöscht. Fehlt sie (ältere Releases, eigener Spiegel über `RIMPERIO_BASE_URL`): Hinweis und weiter.
- **`installer/windows/install-agent.ps1`:** lädt erst in eine Zwischendatei, prüft dort die Prüfsumme und ersetzt erst dann das Programm des Dienstes.
- Durchgesehen ohne Befund: Weiterleitung (`relay.go`, nur LAN-Ziele, je Verbindung geprüft), Tunnel (nur Ports 3389/5900), DSM-Seite (`dsmui.go`, html/template, Token gegen DSM-Sitzung), Rechte der Konfiguration (0600/0700 bzw. ACL nur SYSTEM/Administratoren).

## 0.11.0 — Agent per Active Directory (GPO)

### Added
- **`Install-RimperioAgent.ps1`** (Computer-Startskript, `server/backend/app/assets/gpo/`): installiert den Agent per MSI, wenn der Dienst fehlt (MSI erst lokal kopiert), aktualisiert ihn, wenn das MSI in der Freigabe neuer ist als das installierte (danach Schlüssel aus der Registry gelöscht), startet einen angehaltenen Dienst, sonst nichts. Standort fest oder AD-Standort, Domänencontroller optional ausgelassen, Exitcode 1618 → nächster Start. Protokoll `ProgramData\RIMPERIO-GPO\gpo-install.log` (Schlüssel maskiert) und Ereignisanzeige, Quelle „RIMPERIO GPO“.
- **`Deploy-RimperioGpo.ps1`** (einmal auf dem DC): Ordner in NETLOGON mit Rechten per SID (Domänencomputer bzw. Gruppe + Domänencontroller lesen, SYSTEM/Administratoren/Domänen-Admins voll, Vererbung aus), GPO mit Startskript (`scripts.ini`, `gPCMachineExtensionNames`, Versionszähler in AD und `GPT.INI`), „immer auf das Netzwerk warten“ und 60 s Start-Wartezeit, Benutzerteil aus, Verknüpfung mit OUs (DN oder Name, sonst Auswahl), optional Sicherheitsfilter; `-Remove` nimmt alles wieder heraus. Zeigt die Signatur des MSI.
- **CI:** beide Skripte durch den Parser von PowerShell 7 und Windows PowerShell 5.1; das Startskript installiert das frisch gebaute MSI aus einer nachgebauten Freigabe, ein zweiter Lauf ändert nichts, ein angehaltener Dienst wird wieder gestartet.

## 0.11.0

### Fixed
- **`install-agent.ps1`:** Der Einzeiler im Kopf zeigte auf `main/installer/windows/…` (404), richtig ist `main/agent/installer/windows/…`; Verweis auf `agent/installer/README.md` korrigiert. Der Installer läuft jetzt auch über WinRM (Einbinden aus der Netzwerksuche).

## 0.7.1 — Logs über den Agent, DSM-Seite am echten NAS

### Fixed
- **App „RIMPERIO Agent“ zeigte nur „Seite nicht gefunden“** (`internal/core/dsmui.go`): DSM 7 lässt Pakete `login.cgi` nicht ausführen (Permission denied), die Anmeldeprüfung scheiterte und die Seite antwortete mit 403 – DSM ersetzt solche Antworten durch seine 404-Seite. Jetzt holt der Browser den SynoToken (`/webman/login.cgi`, wie die DSM-Oberfläche) über eine kurze Ladeseite und schickt ihn mit; geprüft wird er mit `authenticate.cgi` (auf dem NAS bestätigt). Antworten immer mit 200, Fehler stehen in der Seite. Formulare tragen den Token als `SynoToken`.
- **Patch-Suche auf Synology DSM** (`patch_linux.go`): klare Meldung statt „kein unterstützter Paketmanager“ – DSM- und Paket-Updates laufen über Geräte → NAS.
- **Tests:** `dsmui_test.go` (Ladeseite ohne Token, kein Zugang mit ungültiger Sitzung, Token-Prüfung mit nachgebautem `authenticate.cgi`, ungültige Zeichen im Token, Nicht-Admin).

### Added
- **Ein Agent für alles: Logs** (`internal/core/logship.go`, `logs_linux.go`, `logs_windows.go`, `logs_parse.go`): Der Agent liest die Logs seines Rechners und schickt sie an `/api/rmm/agent/logs` – Linux aus journald (`journalctl -o json --after-cursor`, Leseposition `var/agent-logs.cursor`), Windows aus dem Ereignisprotokoll über `wevtapi.dll` (EvtQuery/EvtRender/EvtFormatMessage, Leseposition je Kanal in `ProgramData\RIMPERIO\logs.pos`, geleerte Protokolle werden erkannt). An/aus und Mindeststufe kommen mit dem Check-in (`logs`); ein älterer Server schickt nichts – dann bleibt es aus. Pakete bis 500 Einträge, Position rückt erst nach Annahme vor; 5xx/Netz → dasselbe Paket mit wachsender Pause (bis 5 min), 503 mit Retry-After, 400/413/422 → verwerfen und weiter, 404 → älterer Server, später erneut. Auf einem Synology-Paket aus (DSM schickt per Syslog).
- **Früherer Log-Agent:** Läuft noch `rimperio-log-agent` (Linux) bzw. die Aufgabe `RIMPERIOAgent` (Windows), schweigt der Agent. `install-agent.sh` löst ihn ab (Dienst weg, `lib/log-agent.py` und `etc/log-agent.json` gelöscht, Leseposition `var/log-agent.cursor` übernommen) und gibt dem Dienst die Gruppe `systemd-journal` (sonst `adm`); `--keep-log-agent` lässt ihn stehen. `install-agent.ps1` entfernt die alte Aufgabe samt Skript und Konfiguration; `-KeepLogAgent` lässt sie stehen.
- **Tests:** `logship_test.go` (journald-JSON, Windows-XML inkl. Überwachung fehlgeschlagen, Senden mit allen Ausgängen, Position erst nach Erfolg, Schweigen bei altem Log-Agent), `logs_linux_test.go` (nachgebildetes journalctl, Übernahme der alten Leseposition, ungültiger Cursor).

### Changed
- `Client`: Fehlerantworten sind jetzt `*HTTPError` (Status, Text, Retry-After) – die Meldung bleibt gleich.

## 0.6.0 — Seite im DSM-Hauptmenü

### Added
- **`rimperio-agent dsm-ui`** (`internal/core/dsmui.go`): CGI für die App „RIMPERIO Agent“ im DSM-Hauptmenü. Zeigt Zustand (läuft laut PID-Datei des Pakets, angemeldet/wartet, Server, Agent-ID, Standort, Version, letzte 40 Protokollzeilen) und ändert Server-Adresse, Einladung, Standort und Zertifikatsprüfung; danach Neustart über `start-stop-status restart`. Mit neuer Einladung werden `agent_uid`/`agent_token` verworfen und der Agent meldet sich neu an; ohne bleibt die Anmeldung. Zugang nur für DSM-Administratoren: Sitzung über `login.cgi` (SynoToken) und `authenticate.cgi`, Gruppe `administrators` aus `/etc/group`; gelingt das nicht, zeigt die Seite nichts. Änderungen brauchen den SynoToken im Formular.
- **Tests:** `dsmui_test.go` (kein Zugang ohne Sitzung bzw. für Nicht-Admins, Escaping, Token-Prüfung, neue Einladung, Adresse ändern mit Anmeldung, Prüfung der Adresse).

## 0.5.0 — Weiterleitung für Geräte am Standort

### Added
- **Weiterleitung** (`internal/core/relay.go`): HTTP-Anfragen des Servers aus der Warte-Verbindung im eigenen Netz stellen und das Ergebnis an `/api/rmm/agent/relay-results` schicken – für ein NAS an einem anderen Standort. Nur lokale Ziele (privat, Loopback, Link-Local, CGNAT), geprüft an der angewählten IP; nie über einen Proxy; 3xx nicht selbst verfolgen; 8 gleichzeitig, Antwort bis 32 MB; Zertifikat der Gegenstelle auf Wunsch. Einstellung `relay` in `agent.json` (`lan`/`any`/`off`), `RIMPERIO_RELAY` hat Vorrang. Die Warte-Anfrage kündigt `{"caps": ["relay"]}` an.
- **Synology DSM erkennen** (`internal/core/appliance.go`): `/etc.defaults/VERSION`, Modell aus `/proc/sys/kernel/syno_hw_version` bzw. `synoinfo.conf`; Inventur-Feld `appliance` (`vendor`, `model`, `version`, `build`, `packaged`), OS „Synology DSM 7.x-…“.
- **Als DSM-Paket „RIMPERIO Agent“:** `RIMPERIO_PACKAGE=synology` markiert die Inventur (`appliance.packaged`); eine Deinstallation aus der Oberfläche löscht nur die Anmeldung und hält an – das Paket entfernt DSM.
- **`rimperio-agent foreground`**: läuft ohne Dienstmanager bis SIGTERM (Paket, Container).
- **Tests:** `relay_test.go` (Zielprüfung, Einstellung, TLS mit und ohne Prüfung, Kopfzeilen, Fehlerarten, DSM-Erkennung).

### Changed
- `Client.Wait` liefert die ganze Antwort (`commands`, `relay`) und schickt die Fähigkeiten mit.
- Auf einem NAS keine Einplatinen-Angaben mehr (ein ARM-NAS ist kein Raspberry Pi).

## 0.4.0

### Added
- **Tunnel für den Fernzugriff** (`internal/core/tunnel.go`): Auftrag `tunnel` → WebSocket zum Server; Live-Shell (`terminal_unix.go` mit PTY, `terminal_windows.go` mit ConPTY und Pipe-Ersatz) oder TCP nur zu 127.0.0.1:3389/5900.

### Fixed
- Lange Ausgaben behalten Anfang **und** Ende (Abschlussmarken der Server-Skripte gingen verloren).

## 2026.11.27.14.00.00 — Version aus `VERSION`, bereit für SemVer

### Changed
- **Agent-Version kommt aus der Datei `VERSION`** (`-ldflags -X …/core.Version=…` in `build-agent.ps1` und `agent-release.yml`) statt einer fest eingetragenen Konstante, die nie mitgezogen wurde. Ohne diese Angabe gebaut: `0.0.0-dev`.
- `build-agent.ps1`: Versions-Ressource aus SemVer (`1.2.3` → `1.2.3.0`), altes Schema wie bisher.
- `build-msi.ps1`: MSI-Version aus SemVer (`1.2.3`), altes Schema wie bisher (`JJ.MM.TT`).
- `rimperio-agent.wxs`: `MajorUpgrade AllowDowngrades="yes"` — der Wechsel von `26.11.x` auf `0.0.1` ist für Windows Installer ein Rückschritt und wäre sonst mit „neuere Version installiert“ abgebrochen.
- `install-agent.sh`: `version_ge` kennt SemVer; jede SemVer-Version erfüllt die Mindestversion im alten Schema.

## 2026.11.26.22.00.00 — Raspberry Pi, Backup-Aufgabe

### Added
- **32-Bit-ARM:** Release-Binaries `rimperio-agent-linux-armv7` (Pi 2/3/4 mit 32-Bit-System) und `-armv6` (Pi 1, Pi Zero); der Linux-Installer wählt sie an `uname -m` (`armv7l`, `armv8l`, `armv6l`). CI baut `GOARCH=arm GOARM=6` mit.
- **Hardware in der Inventur** (`hardware.go`, `hardware_linux.go`): Modell aus dem Device Tree bzw. DMI, auf Boards SoC-Temperatur und Drosselung über `vcgencmd get_throttled` (Klartext: Unterspannung, Takt gedeckelt, gedrosselt, Temperaturgrenze – jetzt/seit dem Start). Installer: Dienstkonto auf dem Pi in die Gruppe `video`.
- **Hilfsskript `backup-tar`** (`rimperio-helper backup-tar [--exclude=MUSTER …] PFAD …`): Ordner als tar.gz auf die Standardausgabe für Backup-Aufträge – nur absolute, vorhandene Pfade ohne `..`, nur lesen; `--check` meldet, dass es die Aufgabe gibt.

## 2026.11.21.01.00.00 — Befehle kommen sofort an

### Added
- **Warte-Verbindung zum Server** (`liveLoop` in `runner.go`): Der Agent hält neben dem Check-in eine Long-Poll-Anfrage offen und führt Aufträge aus, sobald sie eingereiht werden — nicht erst beim nächsten Check-in (bis 60 s). Lange Aufträge gehen wie bisher an den Hintergrund-Arbeiter. Ältere Server ohne diese Schnittstelle: Der Agent bleibt beim Check-in-Takt.
- Der erste Check-in nach dem Start meldet `restarted`; der Server bricht dann Aufträge ab, die der vorige Prozess nicht mehr fertig bekommen hat.

## 2026.11.20.22.00.00 — Linux: eigenes Dienstkonto statt root, alles unter `/opt/RMM/rimperio`

### Fixed
- **Log-Agent-Stand vom 2026.11.18 wird übernommen.** Auf `main` hieß der Log-Agent zwischenzeitlich `rimperio-logship` (`/opt/rimperio-logship`, root). `logship/install-linux.sh` kennt jetzt beide älteren Fassungen (`/opt/rimperio-agent` und `/opt/rimperio-logship`), übernimmt Schlüssel, Leseposition und Gerätenummer und entfernt Dienst und Verzeichnis der alten Fassung. Neuer Dienstname ist `rimperio-log-agent` unter `/opt/RMM/rimperio`. `server/setup.sh` erkennt beide Altfassungen ebenfalls.
- Installer: geerbte Standard-ACLs auf den eigenen Ordnern werden entfernt, geschriebene Konfigurationen bekommen ausdrücklich `0600` (unter Standard-ACLs gilt `umask` nicht). Der Agent setzt die Rechte seiner Konfiguration beim Speichern ebenfalls ausdrücklich.

### Changed
- **Linux-Agents laufen nicht mehr als root.** Fernwartungs-Agent (`installer/linux/install-agent.sh`) und Log-Agent (`logship/install-linux.sh`) laufen unter einem eigenen Dienstkonto — Standard `rimperio`, wählbar mit `--user` (der Log-Agent fragt im manuellen Modus danach). Fehlt das Konto, legt der Installer es an: Systemkonto ohne Anmeldung und ohne Passwort, im Kommentarfeld „RIMPERIO Agent“ — nur solche Konten entfernt die Deinstallation wieder. root lehnen beide ab. Fernwartungs- und Log-Agent teilen sich ein Konto.
- **Alles unter `/opt/RMM/rimperio`:** `bin/rimperio-agent`, `lib/rimperio-helper`, `lib/log-agent.py` (root, 0755/0644), `etc/agent.json`, `etc/log-agent.json`, `var/` (Dienstkonto, 0600/0700). Außerhalb nur, was systemd und sudo verlangen: die Unit-Dateien und `/etc/sudoers.d/rimperio-agent`. Die Ordner über dem Hilfsskript müssen root gehören und dürfen für andere nicht beschreibbar sein — der Installer prüft das.
- **Fernwartung: root nur über ein Hilfsskript.** Paketlisten auffrischen, freigegebene Updates einspielen, Neustart und Deinstallation laufen über `lib/rimperio-helper` per `sudo -n`. Die sudo-Regel erlaubt dem Konto nur dieses Skript; es prüft jede Angabe selbst (Paketnamen ohne Pfade, Optionen und Paketdateien, `--only-upgrade`, Minuten als Zahl) und ignoriert die Umgebung des Aufrufers. `--sudo limited` (Standard), `full` (zusätzlich `sudo` für Befehle aus der Oberfläche) oder `none` (keine Updates, kein Neustart aus der Ferne). Befehle aus der Oberfläche laufen als Dienstkonto. Fehlen die Rechte, sagt das Ergebnis es im Klartext.
- **Deinstallation aus der Oberfläche unter Linux:** Das Hilfsskript übergibt an eine kurzlebige systemd-Unit (sonst beendete das Stoppen des Dienstes auch das Skript) und entfernt Dienst, Programm, Konfiguration, sudo-Regel und — wenn nicht noch der Log-Agent darunter läuft — Konto und `/opt/RMM/rimperio`.
- **Docker** über die Gruppe `docker`, nur für den Dienst (`SupplementaryGroups`, `--no-docker` lässt sie weg). Kann der Agent ein Compose-Projekt nicht lesen (Dateien oder `.env` gehören root), erneuert er den Container über die Docker-API.
- **Log-Agent:** Dienst heißt `rimperio-log-agent`. Journal über die Gruppe `systemd-journal`, `ProtectSystem=strict`, `NoNewPrivileges`, schreiben nur nach `var/`.
- **Aktualisieren ohne neue Anmeldung:** Ein zweiter Lauf beider Installer behält die Anmeldung (`--secret` bzw. `--fqdn`/`--token` nicht nötig).
- **Ältere Installationen werden übernommen:** Fernwartung (root, `/usr/local/bin`, `/etc/rimperio`) samt Anmeldung; Log-Agent (root, `/opt/rimperio-agent`) samt Schlüssel, Leseposition und Gerätenummer. Ein älterer Log-Agent unter dem Dienstnamen `rimperio-agent` wird beim Einrichten der Fernwartung umbenannt statt überschrieben.
- `rimperio-agent setup`/`install` verweisen unter Linux auf den Installer. `enroll`, `once` und `run` starten sich, mit sudo gerufen, unter dem Dienstkonto neu. Die Inventur nennt `agent_user`.

### Fixed
- **Log-Agent und Fernwartung schlossen sich aus:** Beide Dienste hießen `rimperio-agent`. Wer den Log-Agent nach der Fernwartung installierte, überschrieb deren Dienst; `install-linux.sh uninstall` stoppte und löschte ihn mit.

## 2026.11.18.21.00.00

### Fixed
- **Linux: Log-Agent überschrieb den RMM-Agent.** Beide richteten den systemd-Dienst `rimperio-agent` ein. Wer zuerst den RMM-Agent und danach den Log-Agent installierte (etwa über `server/setup.sh` auf dem RIMPERIO-Server), dem ersetzte der Log-Agent den Dienst: der Rechner schickte nur noch Logs, Update-Suche und Patch-Läufe kamen nie an. Und die Deinstallation des Log-Agents entfernte den RMM-Dienst gleich mit.
  - Log-Agent heißt jetzt `rimperio-logship` und liegt unter `/opt/rimperio-logship`. Alte Installationen ziehen beim nächsten Aufruf des Installers (auch beim Deinstallieren) selbst um, `agent_id` und Leseposition bleiben erhalten. Ein Dienst `rimperio-agent` wird nur entfernt, wenn er nachweislich das Python-Skript des Log-Agents startet.
  - `install-agent.sh` (RMM) zieht einen vorgefundenen alten Log-Agent ebenfalls um, statt an ihm zu scheitern oder ihn zu übersehen.
- **`install-agent.sh` darf mehrfach laufen.** Ist der Agent schon angemeldet (`/etc/rimperio/agent.json`), wird nur das Programm erneuert und der Dienst neu gestartet — ohne zweite Anmeldung, `--secret` ist dann nicht nötig. Das Programm wird über eine temporäre Datei ersetzt (kein „Text file busy“ bei laufendem Agent). Am Ende prüft der Installer, ob der Dienst wirklich läuft.

### Changed
- Oberfläche: *Log-Quellen* heißt auch auf der Seite so und sagt, dass Patchen den RIMPERIO-Agent unter *Geräte → Rechner* braucht.

## Unveröffentlicht — Sicherheitsdurchsicht

### Security
- **RIMPERIO-Agent (Windows): `agent.json` war für alle Benutzer lesbar.** `0600` gilt unter Windows nicht; `C:\ProgramData\RIMPERIO` erbte die Leserechte der Gruppe „Benutzer“. Damit lagen Agent-Token und während der Installation der Zugangsschlüssel offen. Jetzt: Vererbung aus, Vollzugriff nur für SYSTEM und Administratoren (per SID, sprachunabhängig), gesetzt vor jedem Schreiben. Linux: `/etc/rimperio` auf `0700`.

## 2026.11.07.12.00.00

### Added
- `patch_scan` liefert Klassifizierung (Windows über die festen WSUS-Kennungen), KB, CVEs, Veröffentlichung, Neustartbedarf; Linux: installierte/angebotene Version, Archiv, Sicherheitskennzeichen (apt `*-security`, dnf/yum `updateinfo`), Kernel.
- `patch_apply` installiert nur die übergebenen IDs und startet nach Vorgabe neu (`never`/`if_needed`/`always`).
- `docker_scan` / `docker_update`: Registry-Abgleich ohne Download, Versionsangabe des neuen Images, Neuaufbau über Compose oder Docker-API wie Watchtower, Healthcheck, Zurückrollen, Watchtower-Labels.
- `health_snapshot`: Dienste, fehlgeschlagene Units, Container, Neustartbedarf.
- SNMP-Poller (gosnmp, v1/v2c/v3 inkl. AES-192/256) für zugewiesene Geräte.

### Changed
- Lange Aufträge laufen in einem Hintergrund-Arbeiter; der Check-in bleibt im Takt.

## 2026.10.11.20.00.00

### Fixed
- **Windows-Agent (HTTPS): Ereignisse gingen verloren.** `Get-WinEvent -MaxEvents 100` holte die *neuesten* 100 Ereignisse und filterte dann nach Zeit — mehr als 100 zwischen zwei Durchläufen, und die älteren waren weg. Jetzt: Position je Kanal über die fortlaufende `EventRecordID` (`-FilterXPath "*[System[(EventRecordID > N)]]" -Oldest`), gespeichert in `positions.json` (übersteht Neustarts), höchstens 500 je Kanal und 5.000 je Durchlauf.
- **Windows-Agent: gescheitertes Senden verwarf das Paket.** Die Position rückt jetzt erst nach dem erfolgreichen Senden vor; wiederholt wird nur ab dem gescheiterten Paket, mit wachsender Pause (5 s … 5 min) und `Retry-After`. 400/413/422 werden protokolliert und übersprungen.
- **Windows-Agent: Zeitstempel und Event-ID** werden mitgeschickt — der Server erkennt doppelte Lieferungen, nachgeholte Ereignisse landen zur richtigen Zeit.
- Windows-Agent: geleerte Protokolle (RecordId beginnt neu) werden erkannt.
- Windows-Agent (Syslog-Modus): dieselbe lückenlose Leseposition.
- Aufgabenplanung: kein Zeitlimit mehr (vorher 365 Tage, danach still beendet), 999 statt 3 Neustarts nach Absturz.
- Test unter Windows PowerShell 5.1 mit echtem Systemprotokoll und simuliertem Serverausfall beim 2. Paket: 450 von 450 Ereignissen angekommen, keine doppelt gesendet.

## 2026.10.10.22.00.00

### Fixed
- **Linux-Agent: Endlosschleife bei Teilfehlern** — die Ursache des Ausfalls vom 2026-10-10. Der Agent las den gesamten Rückstand ab der gemerkten Position und schickte ihn in Paketen. Scheiterte *ein* Paket (Server weg, 429, 422 wegen eines zu langen Quellnamens), rückte die Position nicht vor und beim nächsten Durchlauf ging **alles** erneut raus — alle 5 s, für immer. Auf einem Proxmox-Host wurden daraus 14 Mio. Zeilen am Tag, die Platte lief voll. Jetzt: Position rückt nach **jedem** angekommenen Paket vor, höchstens 5.000 Journal-Zeilen pro Durchlauf (gedrosselt, 2 s Pause bei Rückstand), Pakete zu 500 statt 50 Einträgen.
- **Linux-Agent: wachsende Wartezeit nach Fehlern** (5 s, 10 s, 20 s … bis 5 min) statt starr alle 5 s; `Retry-After` vom Server wird beachtet.
- **Linux-Agent: dauerhaft abgelehnte Pakete** (400/413/422) werden protokolliert und übersprungen, statt alles dahinter für immer zu blockieren.
- **Linux-Agent: Zeitstempel und Facility** werden mitgeschickt (`__REALTIME_TIMESTAMP`, `SYSLOG_FACILITY`). Der Server verwirft damit doppelt gelieferte Einträge, nachgeholte Logs landen zur richtigen Zeit. Quellnamen werden auf die 100 Zeichen des Servers gekürzt.
- **Linux-Agent: `journalctl` blockiert nicht mehr** an vollem stderr-Puffer und lädt den Rückstand nicht mehr komplett in den Speicher.
- **Windows-Agent: mehrzeilige Meldungen gingen verloren** — `Substring` rechnete mit der Länge vor dem Ersetzen der Zeilenumbrüche und warf; `catch {}` verschluckte das samt Rest des Kanals (Test: 119 von 300 Ereignissen kamen an, jetzt 300).
- **Windows-Agent: Umlaute** — PowerShell 5.1 schickte den Text als ISO-8859-1, der Server lehnte die ganze Lieferung ab. Jetzt UTF-8-Bytes.
- **Windows-Agent: Zeitfenster je Kanal** statt eines gemeinsamen — Ereignisse, die während des Lesens anderer Kanäle entstanden, fielen durch die Lücke.

## 2026.09.23.10.00.00

### Security
- **Jeder Agent holt sich beim Installieren einen eigenen Schlüssel.** Bisher lag auf jedem Rechner derselbe: Wer einen davon aufmachte, hatte den Schlüssel für alle Geräte — und konnte im Namen jedes beliebigen Rechners Logzeilen erfinden oder Geräte samt Logs löschen. Beide Installer (Linux und Windows) tauschen den mitgegebenen Schlüssel jetzt über `POST /api/agents/enroll` gegen einen eigenen, der nur für diesen Rechner gilt. Gespeichert wird nur noch dieser.
- Der mitgegebene Schlüssel darf eine **Einladung** sein (im Web-UI unter Zugangsschlüssel): kurzlebig, zählbar, darf ausschließlich einen Geräteschlüssel anfordern. Damit muss der Generalschlüssel nicht mehr auf jeden Rechner kopiert werden.
- Beim Deinstallieren wird der Schlüssel des Geräts auf dem Server entwertet. Ein deinstallierter Agent lässt keinen gültigen Schlüssel zurück.

### Changed
- Die Abfrage heißt nicht mehr „Agent-Token“, sondern „Zugangsschlüssel“ — und der Text sagt, dass eine Einladung der bessere Weg ist.
- Die Anmeldung im Linux-Installer läuft über `python3` statt `curl`: python3 ist für den Agenten ohnehin Voraussetzung, curl ist auf Minimal-Installationen nicht immer dabei. Eine Abhängigkeit weniger.

### Fixed
- **Die Installation scheitert nicht, wenn der Server die Anmeldung noch nicht kennt.** Antwortet er mit 404 (ältere Fassung) oder ist er gerade nicht erreichbar, wird der mitgegebene Schlüssel eingetragen und die Installation läuft durch. Nur ein ausdrücklich abgelehnter Schlüssel (401/403) bricht ab — dann stimmt er wirklich nicht.

## 2026.09.15.20.00.00
### Added
- **`--proto udp|tcp`** (auch `LOGBOT_PROTO`) für den Syslog-Modus des Linux-Agents. Das
  Protokoll ließ sich bisher nur interaktiv wählen; mit `--yes` war es immer UDP.

### Fixed
- **Linux-Agent erschien als „Windows-Agent“ mit Docker-IP (z. B. `172.18.0.3`).** Der Agent schickte weder Geräteart noch eigene IP mit. Jetzt sendet der Linux-Agent (Dienst **und** Installationstest) `device_type: "linux_agent"` und seine eigene IP (`ip_address`, die Schnittstelle Richtung Server). Die IP stimmt damit auch hinter einem vorgeschalteten Reverse Proxy wie NPM. Ein fester Wert geht über `"ip_address"` in `/opt/logbot-agent/config.json`.
- Windows-Agent sendet ebenfalls `device_type: "windows_agent"`, statt sich auf den Token-Typ zu verlassen.
- Bestehende Installationen: Agent einmal neu installieren (One-Liner erneut ausführen), damit der neue Dienst geschrieben wird. Die falsche Karte korrigiert der Server aber auch ohne Neuinstallation (siehe Backend).
## 2026.09.09.22.00.00
### Added
- **Windows-Agent als Einzeiler.** `install-windows.ps1` nimmt jetzt Parameter entgegen
  (`-Action`, `-Fqdn`, `-Token`, `-Mode`, `-MinLevel`, `-Insecure`, `-Yes`, `-PurgeServer`)
  und läuft ohne Menü durch:
  `& ([scriptblock]::Create((irm <URL>))) -Action install -Fqdn … -Token … -Yes`
  *Warum nicht `irm | iex`:* Eine Pipeline reicht nur Text weiter, Parameter kommen dabei
  nicht an. `[scriptblock]::Create` macht daraus einen echten Skriptblock.
- **Server-Aufräumen unter Windows** (`Remove-ServerEntry`): meldet den Agent beim
  Deinstallieren ab, wie es der Linux-Agent schon konnte.
- **Gerätenummer merken.** Beide Agents speichern die `agent_id`, die der Server bei der
  ersten Lieferung zurückmeldet (`/opt/logbot-agent/agent_id` bzw.
  `%ProgramData%\LogBot-Agent\agent_id`), und nennen sie beim Abmelden.

### Fixed
- **Installer blieb an Rückfragen stehen.** `ask` wartete unbegrenzt auf Eingabe. Über eine
  Pipe (`curl | sudo bash`), per SSH ohne Terminal oder aus einem Automatismus heraus blieb
  das Skript damit an der ersten Frage hängen. Jetzt: 60 s Zeitlimit
  (`LOGBOT_ASK_TIMEOUT`), und ohne nutzbares Terminal wird gar nicht erst gefragt.
- **Deinstallation hing an mehreren Stellen.**
  `systemctl stop` bekommt 20 s, danach wird der Dienst per `SIGKILL` beendet;
  `disable`, `daemon-reload` und der rsyslog-Neustart bekommen ebenfalls Zeitlimits.
  Der Aufruf an den Server hatte **gar kein** Zeitlimit — jetzt 8 s zum Verbinden, 20 s
  insgesamt. Beim Abmelden wird nur noch gefragt, was tatsächlich fehlt.
- **Aufräumen auf dem Server traf womöglich den falschen Eintrag.** Der HTTPS-Agent meldete
  eine MAC, die der Server nie gespeichert hatte, und eine lokale IP, die hinter NAT nicht
  zur gespeicherten passte — übrig blieb der Abgleich über den Hostnamen allein. Jetzt geht
  die gemerkte Gerätenummer mit, und `all_for_hostname` räumt zusätzlich alle weiteren
  Einträge desselben Hostnamens ab (nach einem IP-Wechsel blieben sonst Karteileichen samt
  Logs liegen).
- Windows: eingefügte Adressen mit `https://` und Pfad werden auf den reinen FQDN gekürzt;
  ein nicht erreichbarer Server bricht die Einrichtung nicht mehr ab (der Agent versucht es
  zur Laufzeit ohnehin erneut).

## 2026.07.18.18.30.00
### Fixed
- **Linux-Installer: Tastatureingabe wurde beim One-Liner ignoriert.** Vorher hatte jede Abfrage einen eigenen 5-s-Timeout – bei `curl … | bash` rauschten die Abfragen durch und eine Eingabe innerhalb der 5 s lief ins Leere. Jetzt gibt es **einen** Countdown am Anfang (`interactive_gate`): Wird eine Taste gedrückt, schaltet der Installer auf **manuell** und fragt ab da **alle** Werte blockierend ab (kein Timeout, Eingabe wird abgewartet). Ohne Tastendruck / ohne Terminal (Pipe/cron) läuft alles automatisch mit Standardwerten. Der Tastaturpuffer wird nach dem Aufweck-Tastendruck geleert, damit die erste echte Abfrage nicht sofort den Default nimmt.
- Robustheit: `interactive_gate` liefert im Kein-Terminal-Fall sauber `return 0` – kein `set -e`-Abbruch mehr im vollautomatischen Lauf.

## 2026.07.18.16.00.00
### Added
- **Linux-Agent: One-Liner-Installation (`curl … | bash`).** Der Installer ist jetzt **teilautomatisch** und pipe-tauglich: `curl -sSL <URL> | sudo bash -s -- --fqdn logbot.example.com --token xxxx`. Werte kommen aus **Parametern**, **Umgebungsvariablen** (`LOGBOT_FQDN`, `LOGBOT_TOKEN`, `LOGBOT_MODE`, …) oder auskommentierten **Platzhaltern** im Skript. Vorrang: Parameter > Env > Platzhalter > Abfrage > Default.
- **Teilautomatischer Ablauf:** Jede Rückfrage hat **5 s Timeout** (via `LOGBOT_TIMEOUT` änderbar) und läuft sonst auf Default. Prompts werden aus `/dev/tty` gelesen → auch der `curl | bash`-Weg fragt in einer SSH-Sitzung nach; ohne Terminal (cron) läuft alles ohne Eingabe. `--yes`/`--unattended` unterdrückt alle Rückfragen.
- **Standard ist jetzt HTTPS** (nicht mehr Syslog) – sinnvoll, weil der Server oft nicht lokal liegt. FQDN + Token sind bei HTTPS zwingend (aus Param/Env/Platzhalter), sonst klarer Abbruch. Syslog weiterhin via `--mode syslog`.
- `--help` zeigt alle Aktionen/Parameter.

### Changed
- **Alle Agent-Daten liegen unter `/opt/logbot-agent/*`** – der Journal-Cursor wanderte von `/var/lib/logbot-agent/cursor` nach `/opt/logbot-agent/cursor` (überschreibbar via `LOGBOT_CURSOR`). Deinstallation räumt Altstände unter `/var/lib/logbot-agent` mit auf.
- Kein blockierendes Startmenü mehr: Standardaktion ist direkt `install`; `uninstall` / `uninstall-purge` / `test` als Argument.
- README (Agents + Haupt-README) um One-Liner, Parameter-Tabelle und Platzhalter-Anleitung erweitert.

_Windows-Agent: gleiche One-Liner-/Teilautomatik-Idee ist als Follow-up vorgesehen (noch offen)._

## 2026.07.18.12.00.00
### Added
- **Linux-Agent: HTTPS-Modus.** Der Installer (`install-linux.sh`) fragt jetzt bei der Installation den **Verbindungsmodus** ab: `1) Syslog (rsyslog UDP/TCP)` wie bisher **oder** `2) HTTPS`. Im HTTPS-Modus wird ein schlanker **Python-systemd-Dienst** (`logbot-agent`) eingerichtet, der **alle** Logs aus journald liest und als JSON-Batches (max. 50) verschlüsselt + Token-authentifiziert an `https://<FQDN>/api/agents/ingest` sendet. Nur Python-Standardbibliothek – keine externen Pakete.
- **DNS-/FQDN-basiert:** HTTPS verlangt bei der Installation die Angabe des **FQDN** (optionale IP als Laufzeit-Fallback). Der Dienst löst den FQDN zur Laufzeit erneut auf (DNS-first, IP-Fallback). Damit funktioniert der Weg auch hinter einem Reverse-Proxy (NPM), durch den rohes Syslog nicht geht.
- Robuster Journal-Cursor (`/var/lib/logbot-agent/cursor`): Start „ab jetzt" (keine History-Flut), at-least-once-Auslieferung, überlebt Neustarts, re-seedet bei rotiertem/ungültigem Cursor.
- **Server-Ingest** setzt `device_type` jetzt dynamisch aus dem Agent-Token (`linux` → `linux_agent`, `windows` → `windows_agent`) statt hart `windows_agent`. Frontend zeigt „Linux-Agent" als Typ/Filter.

### Fixed
- **Deinstallation/Menü (Linux):** Fehlerhafte `ä`-Escapes in `echo`-Ausgaben (wurden wörtlich als `ä` statt `ä` ausgegeben) durch echte Umlaute ersetzt. Fehlerhafte awk-Regex `/link\\/ether/` im MAC-Fallback der Server-Purge korrigiert (`$1=="link/ether"`). Server-Purge nutzt jetzt ein curl-Options-**Array** statt einer Wort-Split-anfälligen Zeichenkette.
- Deinstallation entfernt jetzt **beide** Modi sauber: rsyslog-Konfig + Queue **und** systemd-Dienst + `/opt/logbot-agent` + Cursor-Verzeichnis. Server-Purge übernimmt Host/Port/Token automatisch aus `config.json`.

## 2026.07.11.13.35.01
### Fixed
- **Linux-Agent: Hostname statt IP im Web.** Die rsyslog-Weiterleitung nutzt jetzt `RSYSLOG_TraditionalForwardFormat` (enthält `<PRI>` + `%HOSTNAME%`) statt `RSYSLOG_TraditionalFileFormat`. Ohne `<PRI>` konnte der Syslog-Server die Nachricht nicht parsen und ordnete die Logs der Absender-IP statt dem Hostnamen zu. Bestehende Installationen einmal neu konfigurieren (Installer → Installieren), damit `/etc/rsyslog.d/99-logbot.conf` neu geschrieben wird.

## 2026.07.09.19.55.08
### Fixed
- **FQDN als LogBot-Server-Adresse** wird jetzt zuverlässig unterstützt (Linux-Installer): robuste DNS-Auflösung über mehrere Methoden (`getent ahosts` → `python3` → `dig`/`host`), zusätzlicher TCP-Reachability-Test. Kein harter Abbruch (`exit 1`) mehr bei nicht sofort auflösbarem Namen — es wird gewarnt und nachgefragt (rsyslog löst zur Laufzeit ohnehin erneut auf).
- Eingegebene IP-Adresse wird nicht mehr heimlich durch einen Reverse-DNS-Namen ersetzt.

### Removed
- `nslookup` als Resolver entfernt (liefert bei NXDOMAIN auf vielen Systemen rc=0 → Falsch-Positive).

_Vorherige Stände: Windows-Agent `2026.02.20.19.00.09`, Agents-README `2026.03.31.17.26.46`._
