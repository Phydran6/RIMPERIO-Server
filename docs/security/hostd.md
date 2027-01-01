# Rechte des Servers: Host-Helfer und Socket Proxy

Seit **0.46** läuft das Backend **ohne Sonderrechte**. Früher hatte es
`privileged`, `pid: host` und `seccomp=unconfined` – wer im Backend Code
ausführen konnte (eine Lücke in einer Bibliothek, ein manipuliertes Update),
hatte damit den ganzen Server. Jetzt gilt:

| Teil | darf | darf nicht |
|------|------|------------|
| **Backend** (Container) | als eigenes Konto (UID 10020) laufen, eigene Volumes beschreiben | root sein, Fähigkeiten haben, ins Dateisystem schreiben (read-only), den Docker-Socket sehen, in den Host wechseln |
| **Socket Proxy** (`docker-proxy`) | Docker lesen (Container, Images, Logs, Ereignisse), Container starten, stoppen, neu starten | Container erzeugen oder löschen, `exec`, Dateien aus Containern holen, Images ziehen, bauen |
| **Host-Helfer** (`rimperio-hostd`) | eine feste Liste von Aktionen (unten) | alles andere – es gibt keinen Befehl „führe das aus“ |

Alles, was das Backend früher selbst auf dem Host erledigte – Update, Rückfall,
Neustart des Servers, Zusatzdienste ein- und ausschalten, die
Compose-Einstellungen, der Datenbank-Umzug, die Sicherheitsupdates des Hosts,
die Netzwerksuche –, geht jetzt über den Host-Helfer.

← [Dokumentation](../README.md)

## Der Host-Helfer

Ein kleines Programm (Teil des Go-Agents, `agent/cmd/rimperio-hostd`), das als
systemd-Dienst auf dem Server läuft:

- **Konto `rimperio-ops`** – ohne Anmeldung, **nie** in der Gruppe `docker`
  (die wäre root auf dem Server).
- **Socket** `/run/rimperio-hostd/hostd.sock` – nur dieser Ordner ist im
  Backend eingehängt. Jede Anfrage kommt nur von den Konten 0 und 10020
  (geprüft über den Kernel, `SO_PEERCRED`). Mit `userns-remap` (seit 0.47)
  sind das auf dem Host die verschobenen Konten, also `<Basis>+10020`; hostd
  liest die Basis aus Docker selbst – siehe [Container-Isolation](userns.md).
- **Ausweis: mTLS mit Zertifikaten aus OpenBao** (seit 0.54, siehe unten).
  Bis dahin – und ohne OpenBao – ein **Token** (gemeinsames Geheimnis).
- **Feste Aktionen** mit festen Parametern. Unbekannte Aktionen, unbekannte
  Parameter und unzulässige Werte werden abgelehnt, bevor irgendetwas läuft.
- **root nur über sudo, und nur für sich selbst:** `rimperio-ops` darf genau
  einen Befehl mit root ausführen – `rimperio-hostd privileged`. Der prüft die
  Anfrage **ein zweites Mal** gegen dieselbe Liste und liest seine Einstellungen
  nur aus `/etc/rimperio-hostd/hostd.conf`, nie vom Aufrufer.
- **Neustart des Servers** über polkit (nur `org.freedesktop.login1.reboot`).
- **Gehärtete Unit:** `ProtectSystem=strict` (schreiben nur im
  Installationsordner und im Arbeitsordner), `ProtectHome`, `PrivateTmp`,
  `PrivateDevices`, `ProtectKernel*`, `RestrictNamespaces`, eng gefasste
  `CapabilityBoundingSet`. `NoNewPrivileges` geht nicht – der Weg zu root führt
  über sudo.
- **Lange Aufgaben** (Update, Datenbank-Umzug, Paketpflege) startet der root-Teil
  als eigene systemd-Unit (`systemd-run`). Sie überleben das Neu-Erzeugen der
  Container, auch des Backends.
- **Protokoll:** `journalctl -u rimperio-hostd` – jede Anfrage mit Aktion,
  Konto, Ergebnis und Dauer, nie mit Parametern (die können Passwörter
  enthalten).

### mTLS statt Token (ab 0.54)

Die PKI in OpenBao (`pki/`, interne Wurzel „RIMPERIO intern“, EC P-256) stellt
zwei Arten von Zertifikaten aus:

| Zertifikat | Name (CN) | Laufzeit | Wer holt es | Wo |
|------------|-----------|----------|-------------|----|
| Server (Socket) | `rimperio-hostd` | 30 Tage, Erneuerung 10 Tage vor Ablauf | der root-Teil des Helfers (eigenes OpenBao-Token) | `/etc/rimperio-hostd/tls/` (root:rimperio-ops, 0640) |
| Client (Backend) | `rimperio-backend` | 24 h, Erneuerung 8 h vor Ablauf | das Backend selbst (AppRole) | nur im RAM; für Nebenprozesse `/tmp/.rimperio-hostd/client.json` im Container (tmpfs, 0600) |

Derselbe Socket spricht TLS 1.3 und – für ältere Backends – einfaches HTTP;
das erste Byte entscheidet. Der Helfer prüft das Client-Zertifikat (unsere CA,
Name `rimperio-backend`, Verwendung „Client“) **und** weiterhin das Konto am
anderen Ende.

**Das Token verschwindet:** Meldet sich das Backend zum ersten Mal mit einem
gültigen Zertifikat, setzt der Helfer `/etc/rimperio-hostd/tls/enforced` und
löscht `<Installation>/secrets/hostd_token`. Ab dann gilt das Token nicht mehr
(Antwort `401 … mTLS nötig`). Ohne Zertifikat gehen nur noch `ping`,
`bao.status` und `bao.login` – der Weg zu OpenBao und damit zum Zertifikat.

**Rückfall:** Spielt ein Update einen Stand vor 0.54 zurück, ruft das
Wartungsskript `rimperio-hostd mtls-reset`: Token gilt wieder, die Kopie für
das Backend ist zurück. Von Hand genauso: `sudo /usr/local/lib/rimperio/rimperio-hostd mtls-reset`.

Was mTLS bringt – und was nicht: Es gibt **keine Anmeldedatei** mehr, die
jemand kopieren und woanders benutzen könnte; das Zertifikat ist nach 24 h
wertlos und lässt sich in OpenBao nachvollziehen. Wer **im Backend** Code
ausführt, kommt weiterhin an die Aktionen des Helfers – genau wie vorher mit
dem Token. Dagegen schützen die feste Aktionsliste und die Prüfungen jeder
Aktion, nicht der Ausweis.

### Die Aktionen

`/usr/local/lib/rimperio/rimperio-hostd actions` listet sie. Ohne root:

| Aktion | wozu |
|--------|------|
| `ping` | Version, Liste der Aktionen |
| `host.facts` | RAM, freier Platz, Kerne (Zusatzdienste: reicht der Server?) |
| `net.info` | Schnittstellen, Routen, DNS-Server und ARP-Tabelle des Servers (Netzwerksuche, DNS-Anzeige) |
| `install.info` | installierte Version, Git-Stand, [Unterschriftspflicht](release-signing.md) und geprüfte Prüfsummen |
| `release.verify` | prüft eine Unterschrift mit den hinterlegten Schlüsseln (ändert nichts) |
| `reboot` | Server neu starten (polkit) |

Mit root (über sudo, zweite Prüfung):

| Aktion | wozu | Grenzen |
|--------|------|---------|
| `docker.version` | Systemcheck | – |
| `release.approve` | [Freigabe eines Releases](release-signing.md) mit Passkey ablegen | nur mit gültiger Unterschrift eines Passkeys, den root hinterlegt hat; Passkeys eintragen kann diese Aktion nicht |
| `release.approvals` | gültige Freigaben lesen | jede wird dabei neu geprüft |
| `env.read`, `env.set` | `.env` lesen/schreiben (Zusatzdienste) | lesbar nur `COMPOSE_FILE`, `COMPOSE_PROFILES`, `*_PORT` und die Passwörter der Zusatzdienste; schreibbar nur `COMPOSE_FILE` (nur bekannte Dateien), `COMPOSE_PROFILES` (nur bekannte Dienste) und diese Passwörter |
| `secret.write` | Portainer-Passwort, Postfix-Einstellungen | nur diese zwei Ziele unter `data/` |
| `compose.run` | `up`, `pull`, `rm`, `start`, `stop`, `restart`, `ps` für **einen** Dienst | nur bekannte Dienste, nie das Backend |
| `docker.rm_retired` | abgelöste Dienste (Watchtower, Tugtainer) entfernen | nur diese Namen |
| `docker.image_prune` | ungenutzte Images löschen | – |
| `docker.cleanup` | Build-Cache und Images ohne Namen löschen (ab 0.97) | nur `cache_hours` (Alter des Caches); nie Volumes, Container oder benannte Images |
| `disk.usage` | Größe der größten Ordner (`du`), für *Speicherplatz* (ab 0.97) | keine Parameter; nur Ordnernamen bis zur vierten Ebene, nie Inhalte |
| `override.read`, `override.check`, `override.write`, `override.effective` | Compose-Einstellungen der Zusatzdienste (`docker-compose.override.yml`) | siehe unten |
| `update.start`, `update.state`, `update.backups` | Update, Rückfall, Basis-Images auffrischen | Repository und Zweig nur aus `hostd.conf` |
| `dbswitch.start`, `dbswitch.state` | eingebaute ↔ externe Datenbank | Adresse über eine Datei (0600), nicht über die Kommandozeile |
| `host.security` | Sicherheitsupdates des Hosts einrichten (unattended-upgrades/dnf-automatic) | Neustart ja/nein und Uhrzeit |
| `terminal.status`, `terminal.cert` | Terminal im Browser: Stand, kurzlebiges SSH-Zertifikat für einen Sitzungsschlüssel | nur `ssh-ed25519`; Konto nur aus `hostd.conf` (`TERMINAL_USER`), nie root, nie ein root-gleiches Konto; 3 Minuten, ohne Weiterleitungen – siehe [Terminal im Browser](terminal.md) |
| `terminal.harden` | SSH härten / zurücknehmen | feste Datei, `sshd -t` vorher, Rückfall |
| `totp.setup`, `totp.confirm`, `totp.disable` | zweiter Faktor für sudo (pam_oath) | einschalten erst mit gültigem Code, abschalten nur mit gültigem Code |
| `bao.status`, `bao.login` | OpenBao: Stand; entsperren und eine eingepackte, einmal nutzbare Secret-ID für das Backend (gehen auch ohne Zertifikat) | keine Parameter; Adresse nur aus `hostd.conf` (`BAO_ADDR`, nur 127.0.0.1); nie Schlüssel oder Token in der Antwort – siehe [OpenBao](openbao.md) |
| `bao.db` | Datenbank auf kurzlebige Konten aus OpenBao umstellen: startet `rimperio-hostd bao-setup` als eigene Unit (Protokoll `bao-db.log`), weil Backend und Syslog dabei neu starten | keine Parameter; abgelehnt bei externer Datenbank, Cluster oder `RIMPERIO_DB_DYNAMIC=off` – siehe [OpenBao](openbao.md#datenbank-kurzlebige-konten-statt-passwort-ab-053) |
| `bao.unseal` | OpenBao mit dem Wiederherstellungsschlüssel entsperren und die Teile des Hosts neu an den TPM binden; geht auch vor mTLS (versiegelt gibt es kein Zertifikat) | `keys`: 1–5 Teile – siehe [OpenBao](openbao.md#entsperren-und-wiederherstellung-ab-059) |
| `bao.recovery.mark` | Vermerken, wo ein Teil liegt (nur der Ort, nie der Teil; ab 0.60) | `id`: Kennung (8 Hex), `place`: eine Zeile, höchstens 200 Zeichen |
| `bao.snapshot` | Der ganze Tresor für die Sicherung: Raft-Snapshot und das Token des Helfers in einer Box, die nur der Wiederherstellungsschlüssel öffnet (ab 0.61; nur Einzelserver, nur mit Wiederherstellungsschlüssel) | keine Parameter – siehe [OpenBao](openbao.md#der-ganze-tresor-in-der-sicherung-ab-061) |
| `bao.restore` | Tresor aus der Sicherung zurück: prüft die Teile, spielt ein, startet OpenBao neu, entsperrt, bindet neu an den TPM, gibt einen neuen Wiederherstellungsschlüssel zurück (ab 0.61; nur Einzelserver) | `bundle`: Inhalt von `openbao/vault.json`, `keys`: die Teile (1–5) |
| `bao.recovery` | Neuen Wiederherstellungsschlüssel erzeugen (der alte wird ungültig); im Cluster nur auf dem führenden Knoten | `scheme`: `1`, `2of3`, `3of5` |

### Was die Compose-Einstellungen nicht dürfen

Die Anpassungsdatei der Zusatzdienste wäre sonst ein Hintertürchen: ein
`privileged: true` für Caddy, ein Volume `/:/host` für n8n – und das Backend
hätte wieder den Server. Darum prüft der Host-Helfer jede neue Fassung **über
alle Zusatzdienste und ohne Platzhalter aufzulösen** gegen die Grundeinstellung:

- gesperrt sind `privileged`, `pid`, `ipc`, `network_mode`, `userns_mode`,
  `cap_add`, `devices`, `security_opt`, `sysctls`, `volumes_from`, `build`,
  `container_name`, `profiles` und weitere – sie bleiben, wie sie sind;
- neue Host-Ordner nur unter `<Installation>/data` (Symlinks werden aufgelöst);
- benannte Volumes nur, wenn sie deklariert sind, ohne Treiber-Optionen;
- keine neuen Dienste, nichts am Backend, am Socket Proxy oder am
  Übergangsdienst.

## Der Socket Proxy

`docker-proxy` ([Tecnativa docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy))
mit eigenen Regeln in `server/docker-proxy/haproxy.cfg.template`. Er hängt im
internen Netz `docker` (ohne Ausgang) – nur Backend und Portainer erreichen
ihn. Der Docker-Socket ist **nur dort** eingehängt.

> `docker.sock:ro` allein schützt nicht: „nur lesend“ gilt für die Datei, nicht
> für die API dahinter. Ein Container mit dem Socket kann jeden Container mit
> `/` des Servers starten. Darum die Regeln im Proxy.

**Portainer** spricht ebenfalls nur über den Proxy (`-H tcp://docker-proxy:2375`).
Damit kann Portainer anzeigen und starten/stoppen, aber keine Container mehr
anlegen oder eine Konsole öffnen. Wer das braucht, nimmt Portainer in einer
eigenen Overlay-Datei wieder an den Socket – im Wissen, was das heißt.

## Einrichtung

Macht `install.sh` von selbst (nach dem Bauen der Container), ebenso jedes
Update über die Oberfläche (`rimperio-update.sh`). Von Hand, als root:

```bash
cd /opt/rimperio
docker compose build hostd-bootstrap
sudo sh agent/hostd/install-from-image.sh /opt/rimperio
```

Entfernen: `sudo sh agent/hostd/install-hostd.sh --uninstall`.

| Was | Wo |
|-----|----|
| Programm | `/usr/local/lib/rimperio/rimperio-hostd` (root, 0755), ab 0.61 auch als `/usr/local/sbin/rimperio-hostd` (Verweis, für `sudo rimperio-hostd …`) |
| Einstellungen | `/etc/rimperio-hostd/hostd.conf` (root:rimperio-ops, 0640) |
| Token | `/etc/rimperio-hostd/token`; bis das Backend mTLS spricht auch `<Installation>/secrets/hostd_token` (root:10020, 0640; mit userns-remap `<Basis>:<Basis>+10020`) |
| mTLS | `/etc/rimperio-hostd/tls/` – `ca.pem`, `server.pem`, `server.key` (root:rimperio-ops, 0640), `enforced` (Token abgeschaltet) |
| sudo | `/etc/sudoers.d/rimperio-hostd` |
| polkit | `/etc/polkit-1/rules.d/60-rimperio-hostd.rules` |
| Dienst | `rimperio-hostd.service` |
| Arbeitsordner | `/var/lib/rimperio-hostd` (root, 0700) |
| OpenBao | `/etc/rimperio-hostd/openbao.json` – nur Angaben; Entsperr-Teile in `openbao.cred` (TPM), Token in `openbao-token.cred` (je root, 0600, `systemd-creds`, ab 0.59) |
| Entsperren beim Start | `rimperio-openbao-unseal.service` (`bao-unseal --boot`); der Helfer darf `/dev/tpmrm0` nutzen |

**Eine Installation je Server.** Laufen zwei Instanzen auf einem Server
(`install.sh --instance`), gehört der Helfer der ersten; die zweite läuft ohne
Update und Neustart aus der Oberfläche (Update per Einzeiler).

**Ohne systemd** (etwa Docker Desktop) gibt es den Helfer nicht. RIMPERIO läuft
trotzdem – nur ohne Update, Neustart und Zusatzdienste aus der Oberfläche.

## Umstieg von älteren Versionen

Ältere Installationen aktualisieren mit ihrem **alten** Wartungsskript – das
kennt den Host-Helfer nicht. Dafür gibt es den Einmal-Dienst
**`hostd-bootstrap`**: Er startet mit dem Stack, richtet den Helfer ein, wenn er
fehlt oder veraltet ist, und beendet sich. Kein Netz, kein Neustart, keine
Ports. Er ist die einzige verbleibende Ausnahme mit `privileged` und **fällt mit
der übernächsten Version weg**.

### Notfall: das alte Verhalten für eine Version

Klappt etwas nicht, gibt es für die 0.46.x noch das Overlay
`server/deploy/privileged.yml` – das Backend läuft dann wieder wie vor 0.46
(privileged, pid: host, als root), die alte Konsole ist wieder da:

```bash
cd /opt/rimperio
# in der .env:
COMPOSE_FILE=docker-compose.yml:server/deploy/privileged.yml
docker compose up -d
```

Der Systemcheck warnt, solange es aktiv ist. **Bitte melden, was nicht ging** –
das Overlay entfällt mit der nächsten Version.

### Was sich sonst ändert

- **Konsole im Browser:** Eine Root-Shell aus dem Container gibt es nicht mehr.
  Das neue Terminal (SSH als normaler Benutzer, `sudo` mit Passwort) folgt; bis
  dahin per SSH auf den Server.
- **DNS des Backends:** `/etc/resolv.conf` ist mit dem schreibgeschützten
  Dateisystem nicht mehr beschreibbar. Das Backend nutzt den DNS des Servers
  (über Docker). Eigene DNS-Server stellt man auf dem Server ein.
- **Ping in der Netzwerksuche** läuft ohne Rohsockets (unprivilegierter
  ICMP-Socket); geht das nicht, bleiben TCP und die ARP-Tabelle des Servers.

## Fehlersuche

| Meldung | Ursache | Abhilfe |
|---------|---------|---------|
| „Der Host-Helfer (rimperio-hostd) ist nicht erreichbar“ | Dienst fehlt oder läuft nicht | `systemctl status rimperio-hostd`, sonst einrichten (oben) |
| `nicht berechtigt` (HTTP 401) | Token passt nicht oder falsches Konto | `sudo sh agent/hostd/install-from-image.sh /opt/rimperio` (behält das Token), Backend neu starten |
| `unbekannte Aktion` | Backend neuer als der Helfer | Helfer neu einrichten (oben) |
| Compose lehnt die Einstellung ab | die Anpassung verletzt eine Regel oben | Meldung lesen – sie nennt Feld und Dienst |

## Wie es weitergeht

Der Host-Helfer ist der erste von fünf Schritten:

1. **Socket Proxy und Host-Helfer, Backend ohne Rechte** – 0.46
2. userns-remap im ISO und Installer – 0.47 ([Container-Isolation](userns.md))
3. Terminal über SSH als normaler Benutzer, kurzlebige SSH-Zertifikate – 0.50
   ([Terminal im Browser](terminal.md))
4. OpenBao: keine Zugangsdaten mehr in Datenbank und Dateien – 0.52 alle
   Zugangsdaten in OpenBao ([OpenBao](openbao.md)); danach kurzlebige
   Datenbank-Konten, mTLS statt des Tokens oben, Cluster
5. Entsperren über das TPM, Wiederherstellungsschlüssel mit Assistent

## Geprüft wird das in der CI

- `security`-Job: keine Compose-Datei gibt einem Dienst `privileged`,
  `pid: host` oder den Docker-Socket außer den vorgesehenen
  (`scripts/security-check.py`); die Aktionsliste (unbekannte Aktion,
  unbekannter Parameter, root-Teil nur für root-Aktionen); die Regeln des Socket
  Proxys gegen einen echten Proxy (`scripts/check.sh proxy`); Trivy als Bericht.
- Smoke: Host-Helfer über `hostd-bootstrap` eingerichtet, Backend als UID 10020
  ohne Fähigkeiten, `nsenter`/`mount`/Docker-Socket scheitern im Backend, der
  Proxy erlaubt den Neustart und verbietet `exec` und `create`.
